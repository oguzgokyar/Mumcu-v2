"""Cihaz Köprüsü (Device Gateway) MT5 entegrasyon istemcisi ve köprü servisi.

Mumcu-v2'nin paper otopilot veya manuel işlemlerini https://cihaz.atolyehanem.com
üzerindeki mobil MT5 uygulamasına güvenli, idempotent ve non-blocking biçimde iletir.

Temel güvenlik ilkeleri:
- Varsayılanlar: DG_ENABLED=false, DG_DRY_RUN=true (yanlışlıkla gerçek emir açılmaz).
- Çift emri önlemek için her görev öncesi cihaz kiralaması (lease) alınır/yenilenir
  ve deterministik idempotency_key gönderilir.
- Hızlı tick yolunu (_exit_lock, <5 ms) asla bloklamaz; ağ çağrıları arka plan görevlerinde
  çalışır ve tüm sonuçlar audit_events tablosuna + WebSocket'e kaydedilir.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.backend.common.types import TradeRecord
from app.backend.storage.db import DatabaseManager

logger = logging.getLogger(__name__)

EventHook = Callable[[str, dict[str, Any]], Awaitable[None] | None]

TERMINAL_TASK_STATUSES = {
    "succeeded",
    "completed",
    "done",
    "ok",
    "failed",
    "error",
    "cancelled",
    "canceled",
    "expired",
    "timeout",
}
SUCCESS_TASK_STATUSES = {"succeeded", "completed", "done", "ok"}
SL_TP_EXIT_REASONS = {"SL", "TP", "SL_HIT", "TP_HIT"}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(lo, min(hi, int(raw.strip())))
    except ValueError:
        return default


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(lo, min(hi, float(raw.strip())))
    except ValueError:
        return default


class DeviceGatewayError(RuntimeError):
    """Cihaz Köprüsü HTTP/ağ/görev hataları."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class DeviceGatewayConfig(BaseModel):
    enabled: bool = False
    dry_run: bool = True
    base_url: str = "https://cihaz.atolyehanem.com"
    api_key: str = ""
    device_serial: str = "TEL1"
    account_id: str = ""
    webhook_secret: str = ""
    lease_ttl_s: int = Field(default=300, ge=10, le=3600)
    task_timeout_s: float = Field(default=45.0, ge=2.0, le=300.0)
    poll_interval_s: float = Field(default=1.0, ge=0.05, le=10.0)
    close_on_sl_tp: bool = False

    @classmethod
    def from_env(cls) -> "DeviceGatewayConfig":
        return cls(
            enabled=_env_bool("DG_ENABLED", False),
            dry_run=_env_bool("DG_DRY_RUN", True),
            base_url=(os.getenv("DG_BASE_URL") or "https://cihaz.atolyehanem.com").strip().rstrip("/"),
            api_key=(os.getenv("DG_API_KEY") or "").strip(),
            device_serial=(os.getenv("DG_DEVICE_SERIAL") or "TEL1").strip(),
            account_id=(os.getenv("DG_ACCOUNT_ID") or "").strip(),
            webhook_secret=(os.getenv("DG_WEBHOOK_SECRET") or "").strip(),
            lease_ttl_s=_env_int("DG_LEASE_TTL_S", 300, 10, 3600),
            task_timeout_s=_env_float("DG_TASK_TIMEOUT_S", 45.0, 2.0, 300.0),
            poll_interval_s=_env_float("DG_POLL_INTERVAL_S", 1.0, 0.05, 10.0),
            close_on_sl_tp=_env_bool("DG_CLOSE_ON_SL_TP", False),
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.device_serial and self.account_id)

    @property
    def is_active(self) -> bool:
        return self.enabled and self.is_configured

    def public_dict(self) -> dict[str, Any]:
        """Gizli anahtarları (api_key, webhook_secret) dışarı sızdırmadan yapılandırma özeti."""
        return {
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "configured": self.is_configured,
            "active": self.is_active,
            "base_url": self.base_url,
            "device_serial": self.device_serial,
            "account_id": self.account_id,
            "has_api_key": bool(self.api_key),
            "has_webhook_secret": bool(self.webhook_secret),
            "lease_ttl_s": self.lease_ttl_s,
            "task_timeout_s": self.task_timeout_s,
            "close_on_sl_tp": self.close_on_sl_tp,
        }


class DeviceGatewayConfigUpdate(BaseModel):
    enabled: bool | None = None
    dry_run: bool | None = None
    base_url: str | None = None
    device_serial: str | None = None
    account_id: str | None = None
    lease_ttl_s: int | None = Field(default=None, ge=10, le=3600)
    task_timeout_s: float | None = Field(default=None, ge=2.0, le=300.0)
    close_on_sl_tp: bool | None = None


class DeviceGatewayClient:
    """Device Gateway `/v1/*` REST API için asenkron `httpx` istemcisi."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout_s: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = api_key.strip()
        self.timeout_s = timeout_s
        self._external_client = client is not None
        self._client = client

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout_s),
                headers={"Accept": "application/json"},
            )
            self._external_client = False
        return self._client

    def _auth_headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        return {"Authorization": f"Bearer {self.api_key}"}

    async def aclose(self) -> None:
        if self._client is not None and not self._external_client and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        auth: bool = True,
    ) -> Any:
        client = self._get_client()
        headers = self._auth_headers() if auth else {}
        try:
            resp = await client.request(
                method,
                path,
                json=json_body,
                params=params,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise DeviceGatewayError(f"Ağ hatası ({method} {path}): {exc}") from exc

        if resp.status_code >= 400:
            payload: Any = None
            detail = resp.text[:300]
            try:
                payload = resp.json()
                if isinstance(payload, dict) and "detail" in payload:
                    d = payload["detail"]
                    detail = d.get("message", str(d)) if isinstance(d, dict) else str(d)
            except Exception:
                pass
            raise DeviceGatewayError(
                f"HTTP {resp.status_code} ({method} {path}): {detail}",
                status_code=resp.status_code,
                payload=payload,
            )
        if not resp.content:
            return {}
        return resp.json()

    async def healthz(self) -> dict[str, Any]:
        return await self._request_json("GET", "/healthz", auth=False)

    async def list_devices(self) -> list[dict[str, Any]]:
        data = await self._request_json("GET", "/v1/devices")
        return data if isinstance(data, list) else []

    async def get_device(self, serial: str) -> dict[str, Any]:
        return await self._request_json("GET", f"/v1/devices/{serial}")

    async def get_screenshot(self, serial: str) -> bytes:
        client = self._get_client()
        try:
            resp = await client.get(
                f"/v1/devices/{serial}/screenshot",
                headers=self._auth_headers(),
            )
        except httpx.HTTPError as exc:
            raise DeviceGatewayError(f"Ekran görüntüsü ağ hatası: {exc}") from exc
        if resp.status_code >= 400:
            raise DeviceGatewayError(
                f"Ekran görüntüsü alınamadı (HTTP {resp.status_code})",
                status_code=resp.status_code,
            )
        return resp.content

    async def acquire_lease(self, serial: str, ttl_s: int = 300) -> dict[str, Any]:
        return await self._request_json(
            "POST",
            f"/v1/devices/{serial}/lease",
            json_body={"ttl_s": int(ttl_s)},
        )

    async def renew_lease(self, serial: str, ttl_s: int = 300) -> dict[str, Any]:
        return await self._request_json(
            "POST",
            f"/v1/devices/{serial}/lease/renew",
            json_body={"ttl_s": int(ttl_s)},
        )

    async def release_lease(self, serial: str) -> dict[str, Any]:
        return await self._request_json("DELETE", f"/v1/devices/{serial}/lease")

    async def create_task(
        self,
        serial: str,
        *,
        skill: str,
        action: str,
        params: dict[str, Any],
        idempotency_key: str | None = None,
        dry_run: bool = False,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "skill": skill,
            "action": action,
            "params": params,
            "dry_run": bool(dry_run),
        }
        if idempotency_key:
            body["idempotency_key"] = idempotency_key[:128]
        if expires_at:
            body["expires_at"] = expires_at
        return await self._request_json("POST", f"/v1/devices/{serial}/tasks", json_body=body)

    async def get_task(self, task_id: str) -> dict[str, Any]:
        return await self._request_json("GET", f"/v1/tasks/{task_id}")

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        return await self._request_json("POST", f"/v1/tasks/{task_id}/cancel")

    async def wait_task(
        self,
        task_id: str,
        *,
        timeout_s: float = 45.0,
        poll_interval_s: float = 1.0,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        last: dict[str, Any] = {}
        while True:
            last = await self.get_task(task_id)
            status = str(last.get("status") or "").strip().lower()
            if status in TERMINAL_TASK_STATUSES:
                return last
            if time.monotonic() >= deadline:
                raise DeviceGatewayError(
                    f"Görev zaman aşımına uğradı ({task_id}, son durum: {status or 'unknown'})",
                    payload=last,
                )
            await asyncio.sleep(poll_interval_s)

    async def kill_switch(self, active: bool, scope: str = "client") -> dict[str, Any]:
        return await self._request_json(
            "POST",
            "/v1/kill-switch",
            json_body={"active": bool(active), "scope": scope},
        )


class DeviceGatewayBridge:
    """Mumcu-v2 işlem yaşam döngüsü ile Cihaz Köprüsü arasındaki orkestratör."""

    KV_KEY = "device_gateway_config"

    def __init__(
        self,
        db: DatabaseManager,
        config: DeviceGatewayConfig | None = None,
        client: DeviceGatewayClient | None = None,
        on_event: EventHook | None = None,
    ) -> None:
        self.db = db
        self._base_config = config or DeviceGatewayConfig.from_env()
        self._injected_client = client
        self._client: DeviceGatewayClient | None = client
        self._client_key: tuple[str, str] | None = None
        self.on_event = on_event

        self._lease_lock = asyncio.Lock()
        self._lease_serial: str | None = None
        self._lease_expires_at: float = 0.0
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self.last_event: dict[str, Any] | None = None
        self.kill_switch_active: bool = False

    # ---------- Config ----------

    def get_config(self) -> DeviceGatewayConfig:
        base = self._base_config.model_dump()
        override = self.db.get_kv(self.KV_KEY, {}) or {}
        if isinstance(override, dict):
            allowed = {
                "enabled",
                "dry_run",
                "base_url",
                "device_serial",
                "account_id",
                "lease_ttl_s",
                "task_timeout_s",
                "close_on_sl_tp",
            }
            for k in allowed:
                if k in override and override[k] is not None:
                    base[k] = override[k]
        base["base_url"] = str(base["base_url"]).strip().rstrip("/")
        return DeviceGatewayConfig(**base)

    def update_config(self, patch: DeviceGatewayConfigUpdate) -> DeviceGatewayConfig:
        current = self.db.get_kv(self.KV_KEY, {}) or {}
        if not isinstance(current, dict):
            current = {}
        updates = patch.model_dump(exclude_none=True)
        if "base_url" in updates:
            updates["base_url"] = updates["base_url"].strip().rstrip("/")
        current.update(updates)
        self.db.set_kv(self.KV_KEY, current)
        cfg = self.get_config()
        self._audit(
            "BRIDGE_CONFIG_UPDATED",
            f"Cihaz Köprüsü güncellendi (aktif={cfg.enabled}, dry_run={cfg.dry_run}, cihaz={cfg.device_serial})",
            severity="INFO",
            details=cfg.public_dict(),
        )
        return cfg

    def get_status(self) -> dict[str, Any]:
        cfg = self.get_config()
        now_m = time.monotonic()
        lease_remaining = max(0, int(self._lease_expires_at - now_m)) if self._lease_serial == cfg.device_serial else 0
        return {
            **cfg.public_dict(),
            "lease_active": lease_remaining > 0,
            "lease_remaining_s": lease_remaining,
            "pending_jobs": len(self._pending_tasks),
            "kill_switch_active": self.kill_switch_active,
            "last_event": self.last_event,
        }

    # ---------- Internal Client & Lease ----------

    def _get_client(self, cfg: DeviceGatewayConfig) -> DeviceGatewayClient:
        if self._injected_client is not None:
            return self._injected_client
        key = (cfg.base_url, cfg.api_key)
        if self._client is None or self._client_key != key:
            self._client = DeviceGatewayClient(base_url=cfg.base_url, api_key=cfg.api_key)
            self._client_key = key
        return self._client

    async def _ensure_lease(self, cfg: DeviceGatewayConfig) -> None:
        async with self._lease_lock:
            client = self._get_client(cfg)
            now_m = time.monotonic()
            renew_margin = min(60.0, cfg.lease_ttl_s * 0.25)
            if self._lease_serial == cfg.device_serial and (self._lease_expires_at - now_m) > renew_margin:
                return
            if self._lease_serial == cfg.device_serial and self._lease_expires_at > now_m:
                try:
                    await client.renew_lease(cfg.device_serial, ttl_s=cfg.lease_ttl_s)
                    self._lease_expires_at = time.monotonic() + cfg.lease_ttl_s
                    return
                except DeviceGatewayError:
                    pass
            await client.acquire_lease(cfg.device_serial, ttl_s=cfg.lease_ttl_s)
            self._lease_serial = cfg.device_serial
            self._lease_expires_at = time.monotonic() + cfg.lease_ttl_s

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            res = self.on_event(event, payload)
            if asyncio.iscoroutine(res):
                try:
                    asyncio.get_running_loop().create_task(res)
                except RuntimeError:
                    pass
        except Exception:
            pass

    def _audit(
        self,
        event_type: str,
        summary: str,
        *,
        severity: str = "INFO",
        symbol: str | None = None,
        strategy_id: str | None = None,
        signal_uid: str | None = None,
        trade_id: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ev = self.db.log_audit(
            category="BRIDGE",
            event_type=event_type,
            summary=summary,
            severity=severity,
            symbol=symbol,
            strategy_id=strategy_id,
            signal_uid=signal_uid,
            trade_id=trade_id,
            details=details,
        )
        self.last_event = ev
        self._emit("audit_event", ev)
        self._emit("bridge_event", ev)
        return ev

    # ---------- Trade Execution ----------

    async def execute_open_order(self, trade: TradeRecord, source: str = "autopilot") -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg.enabled:
            return {"skipped": True, "reason": "disabled"}
        if not cfg.is_configured:
            self._audit(
                "BRIDGE_SKIPPED",
                f"Cihaz Köprüsü eksik yapılandırılmış (API key / cihaz / MT5 hesap ID gerekli)",
                severity="WARNING",
                symbol=trade.symbol,
                strategy_id=trade.strategy_id,
                signal_uid=trade.signal_uid,
                trade_id=trade.id,
            )
            return {"skipped": True, "reason": "not_configured"}

        idem_key = f"mumcu-open-{trade.id or 0}-{(trade.signal_uid or '')[:24]}"
        params = {
            "account_id": cfg.account_id,
            "symbol": trade.symbol,
            "side": trade.direction.value,
            "lot": round(float(trade.lot_size), 4),
            "sl": float(trade.stop_loss),
            "tp": float(trade.take_profit),
        }
        mode_tag = "DRY-RUN" if cfg.dry_run else "LIVE"
        try:
            await self._ensure_lease(cfg)
            client = self._get_client(cfg)
            created = await client.create_task(
                cfg.device_serial,
                skill="mt5",
                action="open_order",
                params=params,
                idempotency_key=idem_key,
                dry_run=cfg.dry_run,
            )
            task_id = str(created.get("task_id") or created.get("id") or "")
            self._audit(
                "BRIDGE_OPEN_SENT",
                f"[{mode_tag}] MT5 emir gönderildi: {trade.symbol} {trade.direction.value} {trade.lot_size} lot ({source})",
                severity="INFO",
                symbol=trade.symbol,
                strategy_id=trade.strategy_id,
                signal_uid=trade.signal_uid,
                trade_id=trade.id,
                details={"task_id": task_id, "idempotency_key": idem_key, "dry_run": cfg.dry_run, "params": params},
            )
            final = await client.wait_task(
                task_id,
                timeout_s=cfg.task_timeout_s,
                poll_interval_s=cfg.poll_interval_s,
            ) if task_id else created
            status = str(final.get("status") or "").lower()
            ok = status in SUCCESS_TASK_STATUSES or (not status and bool(final))
            self._audit(
                "BRIDGE_OPEN_OK" if ok else "BRIDGE_OPEN_FAILED",
                f"[{mode_tag}] MT5 emir {'tamamlandı' if ok else 'başarısız'}: {trade.symbol} {trade.direction.value} (durum={status or 'ok'})",
                severity="SUCCESS" if ok else "WARNING",
                symbol=trade.symbol,
                strategy_id=trade.strategy_id,
                signal_uid=trade.signal_uid,
                trade_id=trade.id,
                details={"task_id": task_id, "status": status, "result": final},
            )
            return {"ok": ok, "task_id": task_id, "task": final}
        except Exception as exc:
            logger.warning("Cihaz Köprüsü open_order hatası (trade=%s): %s", trade.id, exc)
            self._audit(
                "BRIDGE_OPEN_ERROR",
                f"[{mode_tag}] MT5 emir hatası ({trade.symbol}): {exc}",
                severity="WARNING",
                symbol=trade.symbol,
                strategy_id=trade.strategy_id,
                signal_uid=trade.signal_uid,
                trade_id=trade.id,
                details={"idempotency_key": idem_key, "error": str(exc)},
            )
            return {"ok": False, "error": str(exc)}

    async def execute_close_position(self, trade: TradeRecord, reason: str = "MANUAL_CLOSE") -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg.enabled:
            return {"skipped": True, "reason": "disabled"}
        if reason in SL_TP_EXIT_REASONS and not cfg.close_on_sl_tp:
            return {"skipped": True, "reason": "sl_tp_managed_by_mt5"}
        if not cfg.is_configured:
            return {"skipped": True, "reason": "not_configured"}

        idem_key = f"mumcu-close-{trade.id or 0}-{reason.lower()}"
        params = {
            "account_id": cfg.account_id,
            "symbol": trade.symbol,
            "side": trade.direction.value,
            "lot": round(float(trade.lot_size), 4),
        }
        mode_tag = "DRY-RUN" if cfg.dry_run else "LIVE"
        try:
            await self._ensure_lease(cfg)
            client = self._get_client(cfg)
            created = await client.create_task(
                cfg.device_serial,
                skill="mt5",
                action="close_position",
                params=params,
                idempotency_key=idem_key,
                dry_run=cfg.dry_run,
            )
            task_id = str(created.get("task_id") or created.get("id") or "")
            final = await client.wait_task(
                task_id,
                timeout_s=cfg.task_timeout_s,
                poll_interval_s=cfg.poll_interval_s,
            ) if task_id else created
            status = str(final.get("status") or "").lower()
            ok = status in SUCCESS_TASK_STATUSES or (not status and bool(final))
            self._audit(
                "BRIDGE_CLOSE_OK" if ok else "BRIDGE_CLOSE_FAILED",
                f"[{mode_tag}] MT5 pozisyon kapatma {'tamamlandı' if ok else 'başarısız'}: {trade.symbol} ({reason})",
                severity="SUCCESS" if ok else "WARNING",
                symbol=trade.symbol,
                strategy_id=trade.strategy_id,
                signal_uid=trade.signal_uid,
                trade_id=trade.id,
                details={"task_id": task_id, "status": status, "reason": reason, "result": final},
            )
            return {"ok": ok, "task_id": task_id, "task": final}
        except Exception as exc:
            logger.warning("Cihaz Köprüsü close_position hatası (trade=%s): %s", trade.id, exc)
            self._audit(
                "BRIDGE_CLOSE_ERROR",
                f"[{mode_tag}] MT5 kapatma hatası ({trade.symbol}): {exc}",
                severity="WARNING",
                symbol=trade.symbol,
                strategy_id=trade.strategy_id,
                signal_uid=trade.signal_uid,
                trade_id=trade.id,
                details={"idempotency_key": idem_key, "reason": reason, "error": str(exc)},
            )
            return {"ok": False, "error": str(exc)}

    def _schedule(self, coro: Awaitable[Any]) -> asyncio.Task[Any] | None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Event loop yoksa (örn. saf senkron birim testi) sızıntı bırakmadan kapat
            if asyncio.iscoroutine(coro):
                coro.close()
            return None
        task = loop.create_task(coro)
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        return task

    def schedule_open_order(self, trade: TradeRecord, source: str = "autopilot") -> asyncio.Task[Any] | None:
        cfg = self.get_config()
        if not cfg.enabled:
            return None
        return self._schedule(self.execute_open_order(trade, source=source))

    def schedule_close_position(self, trade: TradeRecord, reason: str = "MANUAL_CLOSE") -> asyncio.Task[Any] | None:
        cfg = self.get_config()
        if not cfg.enabled:
            return None
        if reason in SL_TP_EXIT_REASONS and not cfg.close_on_sl_tp:
            return None
        return self._schedule(self.execute_close_position(trade, reason=reason))

    # ---------- Diagnostics & Control ----------

    async def read_positions(self) -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg.is_configured:
            raise DeviceGatewayError("Cihaz Köprüsü yapılandırılmamış (DG_API_KEY, DG_DEVICE_SERIAL, DG_ACCOUNT_ID gerekli)")
        await self._ensure_lease(cfg)
        client = self._get_client(cfg)
        created = await client.create_task(
            cfg.device_serial,
            skill="mt5",
            action="read_positions",
            params={"account_id": cfg.account_id},
            dry_run=False,
        )
        task_id = str(created.get("task_id") or created.get("id") or "")
        final = await client.wait_task(
            task_id,
            timeout_s=cfg.task_timeout_s,
            poll_interval_s=cfg.poll_interval_s,
        ) if task_id else created
        return {"ok": True, "task_id": task_id, "task": final}

    async def list_devices(self) -> list[dict[str, Any]]:
        cfg = self.get_config()
        if not cfg.api_key:
            raise DeviceGatewayError("DG_API_KEY tanımlı değil")
        return await self._get_client(cfg).list_devices()

    async def get_healthz(self) -> dict[str, Any]:
        cfg = self.get_config()
        return await self._get_client(cfg).healthz()

    async def get_screenshot(self) -> bytes:
        cfg = self.get_config()
        if not cfg.api_key or not cfg.device_serial:
            raise DeviceGatewayError("DG_API_KEY ve DG_DEVICE_SERIAL tanımlı olmalı")
        return await self._get_client(cfg).get_screenshot(cfg.device_serial)

    async def set_kill_switch(self, active: bool, scope: str = "client") -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg.api_key:
            raise DeviceGatewayError("DG_API_KEY tanımlı değil")
        res = await self._get_client(cfg).kill_switch(active=active, scope=scope)
        self.kill_switch_active = bool(active)
        self._audit(
            "BRIDGE_KILL_SWITCH",
            f"Cihaz Köprüsü Kill-Switch {'AKTİF' if active else 'KAPALI'} (scope={scope})",
            severity="WARNING" if active else "INFO",
            details={"active": active, "scope": scope, "response": res},
        )
        return res

    async def wait_pending(self) -> None:
        if not self._pending_tasks:
            return
        await asyncio.gather(*list(self._pending_tasks), return_exceptions=True)

    async def aclose(self) -> None:
        for task in list(self._pending_tasks):
            task.cancel()
        if self._pending_tasks:
            await asyncio.gather(*list(self._pending_tasks), return_exceptions=True)
        if self._lease_serial and self._client is not None:
            try:
                await self._client.release_lease(self._lease_serial)
            except Exception:
                pass
            self._lease_serial = None
            self._lease_expires_at = 0.0
        if self._client is not None and self._injected_client is None:
            await self._client.aclose()
        self._client = None
