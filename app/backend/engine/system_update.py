"""Sistem bilgisi, GitHub sürüm kontrolü ve Coolify Webhook güncelleme servisi.

Güvenlik ilkesi:
- Konteyner kendi içinde `git pull` yapmaz; güncelleme yalnızca Coolify Deploy Webhook'u
  tetiklenerek (build + healthcheck + rollback) güvenle yürütülür.
- GitHub PAT ve Coolify API/Webhook anahtarları yalnızca ortam değişkenlerinden okunur ve
  API yanıtlarında asla açık metin olarak döndürülmez.
"""

from __future__ import annotations

import logging
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.backend.common.clock import Clock
from app.backend.providers.historical_archive import get_archive_root
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GITHUB_API_BASE = "https://api.github.com"


def _run_git(args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
        if proc.returncode == 0:
            out = (proc.stdout or "").strip()
            return out or None
    except Exception:
        return None
    return None


def _parse_github_repo_from_git() -> str | None:
    remote = _run_git(["config", "--get", "remote.origin.url"])
    if not remote:
        return None
    cleaned = remote.strip()
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    if "github.com/" in cleaned:
        return cleaned.split("github.com/", 1)[1].strip("/")
    if "github.com:" in cleaned:
        return cleaned.split("github.com:", 1)[1].strip("/")
    return None


class SystemUpdateService:
    """Çalışan sürüm kimliği, GitHub karşılaştırması ve Coolify deploy tetikleyicisi."""

    def __init__(
        self,
        clock: Clock,
        db: DatabaseManager,
        registry: StrategyRegistry,
        cache_ttl_sec: float = 300.0,
        deploy_cooldown_sec: float = 20.0,
    ) -> None:
        self.clock = clock
        self.db = db
        self.registry = registry
        self.cache_ttl_sec = cache_ttl_sec
        self.deploy_cooldown_sec = deploy_cooldown_sec
        self.started_at: datetime = clock.now()
        self._started_mono: float = time.monotonic()

        self._local_meta: dict[str, Any] = self._detect_local_version()
        self._last_check_result: dict[str, Any] | None = None
        self._last_check_mono: float = 0.0
        self._last_deploy_result: dict[str, Any] | None = None
        self._last_deploy_mono: float = 0.0

    def _detect_local_version(self) -> dict[str, Any]:
        env_commit = (os.getenv("APP_COMMIT") or os.getenv("SOURCE_COMMIT") or "").strip()
        env_branch = (os.getenv("APP_BRANCH") or "").strip()
        env_build_time = (os.getenv("APP_BUILD_TIME") or "").strip()
        env_version = (os.getenv("APP_VERSION") or "2.0.0").strip()

        git_commit = None if env_commit else _run_git(["rev-parse", "HEAD"])
        git_branch = None if env_branch else _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
        git_date = _run_git(["show", "-s", "--format=%cI", "HEAD"]) if not env_commit else None
        git_msg = _run_git(["show", "-s", "--format=%s", "HEAD"]) if not env_commit else None

        commit = env_commit or git_commit or ""
        branch = env_branch or git_branch or "master"
        runtime_env = (os.getenv("SMC_RUNTIME_ENV") or "").strip().lower()
        if not runtime_env:
            runtime_env = "docker" if Path("/.dockerenv").exists() else "local"

        return {
            "version": env_version,
            "commit": commit or None,
            "short_commit": commit[:7] if commit else None,
            "branch": branch,
            "build_time": env_build_time or None,
            "commit_date": git_date,
            "commit_message": git_msg,
            "runtime_env": runtime_env,
        }

    def _github_config(self) -> dict[str, Any]:
        repo = (os.getenv("SMC_GITHUB_REPO") or "").strip() or _parse_github_repo_from_git() or ""
        branch = (os.getenv("SMC_GITHUB_BRANCH") or self._local_meta.get("branch") or "master").strip()
        token = (os.getenv("SMC_GITHUB_TOKEN") or "").strip()
        webhook = (os.getenv("COOLIFY_DEPLOY_WEBHOOK_URL") or "").strip()
        coolify_token = (os.getenv("COOLIFY_API_TOKEN") or "").strip()
        auth_enabled = bool(
            (os.getenv("SMC_AUTH_USER") or "").strip()
            and (os.getenv("SMC_AUTH_PASSWORD") or "").strip()
        )
        return {
            "repo": repo,
            "branch": branch,
            "token": token,
            "webhook": webhook,
            "coolify_token": coolify_token,
            "auth_enabled": auth_enabled,
        }

    def get_system_info(self) -> dict[str, Any]:
        cfg = self._github_config()
        uptime_sec = max(0, int(time.monotonic() - self._started_mono))
        return {
            "app": {
                **self._local_meta,
                "started_at": self.started_at.astimezone(timezone.utc).isoformat(),
                "uptime_seconds": uptime_sec,
                "python_version": sys.version.split()[0],
                "platform": f"{platform.system()} {platform.release()}",
            },
            "database": self.db.get_db_stats(),
            "paths": {
                "sqlite_path": str(self.db.db_path),
                "historical_dir": str(get_archive_root()),
                "custom_strategies_dir": str(
                    self.registry.custom_strategies_dir or self.registry.strategies_dir
                ),
                "backups_dir": str(self.db.db_path.parent / "backups"),
            },
            "security": {
                "basic_auth_enabled": cfg["auth_enabled"],
            },
            "integrations": {
                "github_repo": cfg["repo"] or None,
                "github_branch": cfg["branch"],
                "github_configured": bool(cfg["repo"]),
                "github_token_configured": bool(cfg["token"]),
                "coolify_webhook_configured": bool(cfg["webhook"]),
                "coolify_api_token_configured": bool(cfg["coolify_token"]),
            },
            "last_update_check": self._last_check_result,
            "last_deploy_trigger": self._last_deploy_result,
        }

    async def check_github_updates(self, force: bool = False) -> dict[str, Any]:
        now_mono = time.monotonic()
        if (
            not force
            and self._last_check_result is not None
            and (now_mono - self._last_check_mono) < self.cache_ttl_sec
        ):
            return {**self._last_check_result, "cached": True}

        cfg = self._github_config()
        checked_at = self.clock.now().astimezone(timezone.utc).isoformat()
        local_sha = self._local_meta.get("commit")
        base_payload: dict[str, Any] = {
            "checked_at": checked_at,
            "cached": False,
            "repo": cfg["repo"] or None,
            "branch": cfg["branch"],
            "local_commit": local_sha,
            "local_short": local_sha[:7] if local_sha else None,
            "remote_commit": None,
            "remote_short": None,
            "remote_message": None,
            "remote_author": None,
            "remote_date": None,
            "remote_url": None,
            "update_available": False,
            "ahead_by": 0,
            "commits": [],
            "can_trigger_deploy": bool(cfg["webhook"]),
            "error": None,
        }

        if not cfg["repo"]:
            res = {
                **base_payload,
                "status": "not_configured",
                "error": "SMC_GITHUB_REPO ortam değişkeni tanımlı değil.",
            }
            self._last_check_result = res
            self._last_check_mono = now_mono
            return res

        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "SMC-Studio-Updater/2.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if cfg["token"]:
            headers["Authorization"] = f"Bearer {cfg['token']}"

        commit_url = f"{GITHUB_API_BASE}/repos/{cfg['repo']}/commits/{cfg['branch']}"
        try:
            async with httpx.AsyncClient(timeout=12.0, headers=headers) as client:
                resp = await client.get(commit_url)
                if resp.status_code == 401:
                    raise RuntimeError("GitHub token geçersiz veya süresi dolmuş (HTTP 401).")
                if resp.status_code == 403:
                    raise RuntimeError(
                        "GitHub API erişimi reddedildi veya hız sınırına takıldı (HTTP 403). Private repo için SMC_GITHUB_TOKEN tanımlayın."
                    )
                if resp.status_code == 404:
                    raise RuntimeError(
                        f"Repo veya dal bulunamadı ({cfg['repo']}@{cfg['branch']}). Private repo ise SMC_GITHUB_TOKEN (Contents: Read-only) gereklidir."
                    )
                resp.raise_for_status()
                remote_data = resp.json()

                remote_sha = str(remote_data.get("sha") or "")
                commit_obj = remote_data.get("commit") or {}
                author_obj = commit_obj.get("author") or {}
                first_line = str(commit_obj.get("message") or "").splitlines()[0] if commit_obj.get("message") else ""

                base_payload.update(
                    {
                        "remote_commit": remote_sha or None,
                        "remote_short": remote_sha[:7] if remote_sha else None,
                        "remote_message": first_line or None,
                        "remote_author": author_obj.get("name") or (remote_data.get("author") or {}).get("login"),
                        "remote_date": author_obj.get("date"),
                        "remote_url": remote_data.get("html_url"),
                    }
                )

                if not local_sha:
                    res = {
                        **base_payload,
                        "status": "unknown_local",
                        "update_available": False,
                    }
                elif local_sha == remote_sha or remote_sha.startswith(local_sha):
                    res = {
                        **base_payload,
                        "status": "up_to_date",
                        "update_available": False,
                        "ahead_by": 0,
                    }
                else:
                    # Aradaki commit farkını çek
                    commits_list: list[dict[str, Any]] = []
                    ahead_by = 0
                    update_avail = True
                    cmp_url = f"{GITHUB_API_BASE}/repos/{cfg['repo']}/compare/{local_sha}...{remote_sha}"
                    cmp_resp = await client.get(cmp_url)
                    if cmp_resp.status_code == 200:
                        cmp_data = cmp_resp.json()
                        ahead_by = int(cmp_data.get("ahead_by") or 0)
                        cmp_status = str(cmp_data.get("status") or "")
                        if cmp_status == "identical":
                            update_avail = False
                        elif cmp_status == "behind":
                            # Lokal sürüm uzaktan ileride (henüz pushlanmamış yerel commit)
                            update_avail = False
                        raw_commits = cmp_data.get("commits") or []
                        for c in list(reversed(raw_commits))[:15]:
                            c_sha = str(c.get("sha") or "")
                            c_obj = c.get("commit") or {}
                            c_auth = c_obj.get("author") or {}
                            c_msg = str(c_obj.get("message") or "").splitlines()[0] if c_obj.get("message") else ""
                            commits_list.append(
                                {
                                    "sha": c_sha,
                                    "short_sha": c_sha[:7],
                                    "message": c_msg,
                                    "author": c_auth.get("name"),
                                    "date": c_auth.get("date"),
                                    "url": c.get("html_url"),
                                }
                            )
                    else:
                        ahead_by = 1
                        if remote_sha:
                            commits_list.append(
                                {
                                    "sha": remote_sha,
                                    "short_sha": remote_sha[:7],
                                    "message": first_line,
                                    "author": base_payload["remote_author"],
                                    "date": base_payload["remote_date"],
                                    "url": base_payload["remote_url"],
                                }
                            )

                    res = {
                        **base_payload,
                        "status": "update_available" if update_avail else "local_ahead",
                        "update_available": update_avail,
                        "ahead_by": ahead_by,
                        "commits": commits_list,
                    }
        except Exception as exc:
            logger.warning("GitHub sürüm kontrolü hatası: %s", exc)
            res = {
                **base_payload,
                "status": "error",
                "error": str(exc),
            }

        self._last_check_result = res
        self._last_check_mono = now_mono
        return res

    async def trigger_coolify_deploy(self) -> dict[str, Any]:
        cfg = self._github_config()
        webhook_url = cfg["webhook"]
        if not webhook_url:
            raise ValueError(
                "COOLIFY_DEPLOY_WEBHOOK_URL tanımlı değil. Coolify panelinden uygulamanın Manual Deploy Webhook URL'sini ortam değişkenine ekleyin."
            )

        now_mono = time.monotonic()
        elapsed = now_mono - self._last_deploy_mono
        if self._last_deploy_mono > 0 and elapsed < self.deploy_cooldown_sec:
            remaining = int(self.deploy_cooldown_sec - elapsed) + 1
            raise ValueError(f"Güncelleme zaten tetiklendi; yeni istek için {remaining} sn bekleyin.")

        headers = {"User-Agent": "SMC-Studio-Updater/2.0"}
        if cfg["coolify_token"]:
            headers["Authorization"] = f"Bearer {cfg['coolify_token']}"

        triggered_at = self.clock.now().astimezone(timezone.utc).isoformat()
        try:
            async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
                resp = await client.post(webhook_url)
                if resp.status_code == 405:
                    resp = await client.get(webhook_url)
                ok = 200 <= resp.status_code < 300
                body_preview = (resp.text or "").strip()[:300]
                if not ok:
                    raise RuntimeError(f"Coolify webhook HTTP {resp.status_code} döndürdü: {body_preview}")
        except Exception as exc:
            self.db.log_audit(
                category="SYSTEM",
                event_type="COOLIFY_DEPLOY_FAILED",
                severity="ERROR",
                summary=f"Coolify güncelleme tetiklenemedi: {exc}",
            )
            raise RuntimeError(str(exc)) from exc

        result = {
            "ok": True,
            "triggered_at": triggered_at,
            "previous_commit": self._local_meta.get("commit"),
            "previous_short": self._local_meta.get("short_commit"),
            "http_status": resp.status_code,
            "message": "Coolify güncelleme kuyruğa alındı. Yeni sürüm derlenip sağlık kontrolünden geçtiğinde otomatik devreye alınacaktır.",
        }
        self._last_deploy_result = result
        self._last_deploy_mono = now_mono
        self.db.log_audit(
            category="SYSTEM",
            event_type="COOLIFY_DEPLOY_TRIGGERED",
            severity="INFO",
            summary="Ayarlar sayfasından Coolify güncelleme webhook'u tetiklendi",
            details={"previous_commit": self._local_meta.get("short_commit"), "http_status": resp.status_code},
        )
        return result
