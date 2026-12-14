"""Faz 13: Ubuntu VPS / Coolify uyumluluk, DB migration, güvenlik ve güncelleme merkezi testleri."""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.backend.main import create_app
from app.backend.storage.db import SCHEMA_VERSION, DatabaseManager
from app.backend.strategies.registry import STRATEGY_TEMPLATES, StrategyRegistry


def _basic_header(user: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def test_db_schema_migration_and_auto_backup(tmp_path: Path):
    db_path = tmp_path / "studio.db"
    db = DatabaseManager(db_path=db_path)
    assert db.get_schema_version() == SCHEMA_VERSION

    db.set_kv("watchlist_symbols", ["XAUUSD", "EURUSD"])

    def _migrate_v2(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE trades ADD COLUMN vps_note TEXT DEFAULT ''")

    applied = db.run_migrations(migrations=[(2, "trades vps_note kolonu", _migrate_v2)], target_version=2)
    assert applied == [2]
    assert db.get_schema_version() == 2

    # Otomatik migration öncesi yedek oluşmuş olmalı
    backups = list((tmp_path / "backups").glob("studio_pre_v1_to_v2_*.db"))
    assert len(backups) == 1
    assert backups[0].stat().st_size > 0

    # Yeni kolon eklenmiş ve önceki veriler korunmuş olmalı
    assert db.get_watchlist() == ["XAUUSD", "EURUSD"]
    with sqlite3.connect(str(db_path)) as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(trades)").fetchall()]
    assert "vps_note" in cols

    # Tekrar çalıştırıldığında idempotent olmalı
    applied_again = db.run_migrations(migrations=[(2, "trades vps_note kolonu", _migrate_v2)], target_version=2)
    assert applied_again == []


def test_db_online_backup_and_settings_export_import(tmp_path: Path):
    db1 = DatabaseManager(db_path=tmp_path / "src.db")
    db1.set_watchlist(["XAUUSD", "NAS100"])
    db1.set_kv("global_settings", {"risk_pct": 1.25, "scan_interval_sec": 30})

    backup_file = db1.create_backup_file(tmp_path / "manual_backup.db")
    assert backup_file.exists()
    with sqlite3.connect(str(backup_file)) as conn:
        row = conn.execute("SELECT value FROM system_kv WHERE key = 'watchlist_symbols'").fetchone()
    assert row is not None and "NAS100" in row[0]

    bundle = db1.export_settings_bundle()
    assert bundle["format"] == "smc_studio_settings_v1"
    assert bundle["settings"]["watchlist_symbols"] == ["XAUUSD", "NAS100"]

    db2 = DatabaseManager(db_path=tmp_path / "dst.db")
    res = db2.import_settings_bundle(bundle)
    assert res["ok"] is True
    assert "watchlist_symbols" in res["updated_keys"]
    assert db2.get_watchlist() == ["XAUUSD", "NAS100"]
    assert db2.get_kv("global_settings")["risk_pct"] == 1.25

    with pytest.raises(ValueError):
        db2.import_settings_bundle({"settings": {"unknown_key": 123}})


def test_custom_strategies_dir_persistence(tmp_path: Path):
    custom_dir = tmp_path / "persistent_custom_strategies"
    reg = StrategyRegistry(custom_strategies_dir=custom_dir)

    code = STRATEGY_TEMPLATES[0]["code"].replace("custom_momentum_demo", "custom_vps_persist_test")
    saved = reg.save_custom_strategy(code)
    assert saved["ok"] is True
    assert (custom_dir / "custom_vps_persist_test.py").exists()

    # Yeni bir registry örneği (konteyner restart simülasyonu) kalıcı dizinden stratejiyi bulmalı
    reg2 = StrategyRegistry(custom_strategies_dir=custom_dir)
    assert reg2.get("custom_vps_persist_test") is not None
    assert reg2.get_entry("custom_vps_persist_test").is_builtin is False

    deleted = reg2.delete_custom_strategy("custom_vps_persist_test")
    assert deleted["ok"] is True
    assert not (custom_dir / "custom_vps_persist_test.py").exists()


def test_optional_basic_auth_and_secret_masking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SMC_AUTH_USER", "admin")
    monkeypatch.setenv("SMC_AUTH_PASSWORD", "supersecret123")
    monkeypatch.setenv("SMC_GITHUB_REPO", "oguzgokyar/Mumcu-v2")
    monkeypatch.setenv("SMC_GITHUB_TOKEN", "ghp_secret_token_should_never_leak")
    monkeypatch.setenv("COOLIFY_DEPLOY_WEBHOOK_URL", "https://coolify.example.com/api/v1/deploy?uuid=secret-uuid")
    monkeypatch.setenv("COOLIFY_API_TOKEN", "coolify_secret_bearer")

    db = DatabaseManager(db_path=tmp_path / "auth.db")
    app = create_app(db=db, enable_background=False)
    client = TestClient(app)

    # /api/v1/health Coolify healthcheck için her zaman erişilebilir olmalı
    r_health = client.get("/api/v1/health")
    assert r_health.status_code == 200

    # Diğer uçlar kimlik doğrulama istemeli
    r_unauth = client.get("/api/v1/system/info")
    assert r_unauth.status_code == 401
    assert "Basic" in r_unauth.headers.get("www-authenticate", "")

    # Yanlış şifre reddedilmeli
    r_bad = client.get("/api/v1/system/info", headers=_basic_header("admin", "wrong"))
    assert r_bad.status_code == 401

    # Doğru kimlik ile erişim + gizli anahtar sızıntısı olmamalı
    r_ok = client.get("/api/v1/system/info", headers=_basic_header("admin", "supersecret123"))
    assert r_ok.status_code == 200
    body_text = r_ok.text
    assert "ghp_secret_token_should_never_leak" not in body_text
    assert "secret-uuid" not in body_text
    assert "coolify_secret_bearer" not in body_text
    assert "supersecret123" not in body_text

    data = r_ok.json()
    assert data["security"]["basic_auth_enabled"] is True
    assert data["integrations"]["github_token_configured"] is True
    assert data["integrations"]["coolify_webhook_configured"] is True
    assert data["database"]["schema_version"] == SCHEMA_VERSION


def test_github_update_check_and_coolify_deploy_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SMC_AUTH_USER", raising=False)
    monkeypatch.delenv("SMC_AUTH_PASSWORD", raising=False)
    monkeypatch.setenv("APP_COMMIT", "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    monkeypatch.setenv("SMC_GITHUB_REPO", "oguzgokyar/Mumcu-v2")
    monkeypatch.setenv("SMC_GITHUB_BRANCH", "master")
    monkeypatch.setenv("SMC_GITHUB_TOKEN", "ghp_test_token")
    monkeypatch.setenv("COOLIFY_DEPLOY_WEBHOOK_URL", "https://coolify.example.com/api/v1/deploy?uuid=abc")
    monkeypatch.setenv("COOLIFY_API_TOKEN", "coolify_tok")

    called_urls: list[tuple[str, str]] = []

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.headers = kwargs.get("headers") or {}

        async def __aenter__(self) -> "_FakeAsyncClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def get(self, url: str) -> httpx.Response:
            called_urls.append(("GET", url))
            req = httpx.Request("GET", url)
            if url.endswith("/commits/master"):
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                        "html_url": "https://github.com/oguzgokyar/Mumcu-v2/commit/2222222",
                        "commit": {
                            "message": "feat: yeni strateji iyileştirmesi\ndetay",
                            "author": {"name": "Oguz", "date": "2026-12-14T08:00:00Z"},
                        },
                    },
                )
            if "/compare/" in url:
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "status": "ahead",
                        "ahead_by": 2,
                        "behind_by": 0,
                        "commits": [
                            {
                                "sha": "aaaaaaa000000000000000000000000000000001",
                                "html_url": "https://github.com/oguzgokyar/Mumcu-v2/commit/aaaaaaa",
                                "commit": {
                                    "message": "fix: ufak düzeltme",
                                    "author": {"name": "Oguz", "date": "2026-12-14T07:00:00Z"},
                                },
                            },
                            {
                                "sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                                "html_url": "https://github.com/oguzgokyar/Mumcu-v2/commit/2222222",
                                "commit": {
                                    "message": "feat: yeni strateji iyileştirmesi",
                                    "author": {"name": "Oguz", "date": "2026-12-14T08:00:00Z"},
                                },
                            },
                        ],
                    },
                )
            return httpx.Response(404, request=req)

        async def post(self, url: str) -> httpx.Response:
            called_urls.append(("POST", url))
            req = httpx.Request("POST", url)
            assert self.headers.get("Authorization") == "Bearer coolify_tok"
            return httpx.Response(200, request=req, json={"message": "Deployment queued"})

    monkeypatch.setattr("app.backend.engine.system_update.httpx.AsyncClient", _FakeAsyncClient)

    db = DatabaseManager(db_path=tmp_path / "upd.db")
    app = create_app(db=db, enable_background=False)
    client = TestClient(app)

    # 1. Güncelleme kontrolü
    r_chk = client.get("/api/v1/system/updates/check?force=true")
    assert r_chk.status_code == 200
    chk = r_chk.json()
    assert chk["status"] == "update_available"
    assert chk["update_available"] is True
    assert chk["ahead_by"] == 2
    assert chk["local_short"] == "1111111"
    assert chk["remote_short"] == "2222222"
    assert len(chk["commits"]) == 2
    assert chk["can_trigger_deploy"] is True

    # 2. Coolify deploy tetikleme
    r_dep = client.post("/api/v1/system/updates/deploy")
    assert r_dep.status_code == 200
    dep = r_dep.json()
    assert dep["ok"] is True
    assert dep["http_status"] == 200
    assert any(m == "POST" and "coolify.example.com" in u for m, u in called_urls)

    # 3. Cooldown içinde ikinci tetikleme 400 dönmeli
    r_dep2 = client.post("/api/v1/system/updates/deploy")
    assert r_dep2.status_code == 400

    # 4. DB backup indirme + ayar export/import API uçları
    r_bak = client.get("/api/v1/system/backup/db")
    assert r_bak.status_code == 200
    assert r_bak.content.startswith(b"SQLite format 3\x00")

    r_exp = client.get("/api/v1/system/settings/export")
    assert r_exp.status_code == 200
    exp_data = r_exp.json()
    exp_data["settings"]["watchlist_symbols"] = ["XAUUSD", "GBPUSD"]

    r_imp = client.post("/api/v1/system/settings/import", json=exp_data)
    assert r_imp.status_code == 200
    assert db.get_watchlist() == ["XAUUSD", "GBPUSD"]
