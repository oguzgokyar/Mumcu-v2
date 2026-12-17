"""Faz 16: Cihaz Köprüsü (Device Gateway -> Mobil MT5) istemci, otopilot ve REST API testleri."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.backend.common.clock import SimClock
from app.backend.common.types import Direction, SignalRecord
from app.backend.engine.autopilot import PaperAutopilotEngine
from app.backend.engine.device_gateway import (
    DeviceGatewayBridge,
    DeviceGatewayClient,
    DeviceGatewayConfig,
    DeviceGatewayError,
)
from app.backend.main import create_app
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry


def _make_mock_gateway() -> tuple[httpx.AsyncClient, list[dict[str, Any]]]:
    """Cihaz Köprüsü /v1/* sözleşmesini taklit eden sahte HTTP sunucusu."""
    calls: list[dict[str, Any]] = []
    task_polls: dict[str, int] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body: Any = None
        if request.content:
            try:
                body = json.loads(request.content.decode("utf-8"))
            except Exception:
                body = request.content.decode("utf-8", errors="ignore")
        calls.append(
            {
                "method": request.method,
                "path": request.url.path,
                "auth": request.headers.get("authorization"),
                "body": body,
            }
        )
        path = request.url.path

        if path == "/healthz":
            return httpx.Response(200, json={"status": "ok", "devices_online": 1, "skills": ["echo", "mt5"]})

        if request.headers.get("authorization") != "Bearer secret-test-key":
            return httpx.Response(
                401,
                json={"detail": {"code": "unauthorized", "message": "Bearer API anahtarı gerekli"}},
            )

        if path == "/v1/devices" and request.method == "GET":
            return httpx.Response(200, json=[{"serial": "TEL1", "online": True}])

        if path == "/v1/devices/TEL1/lease" and request.method == "POST":
            return httpx.Response(200, json={"serial": "TEL1", "ttl_s": body.get("ttl_s", 300)})

        if path == "/v1/devices/TEL1/lease" and request.method == "DELETE":
            return httpx.Response(200, json={"released": True})

        if path == "/v1/devices/TEL1/screenshot" and request.method == "GET":
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nfake", headers={"content-type": "image/png"})

        if path == "/v1/devices/TEL1/tasks" and request.method == "POST":
            tid = f"task-{len(calls)}"
            task_polls[tid] = 0
            return httpx.Response(202, json={"task_id": tid, "status": "queued", "action": body.get("action")})

        if path.startswith("/v1/tasks/") and request.method == "GET":
            tid = path.rsplit("/", 1)[-1]
            task_polls[tid] = task_polls.get(tid, 0) + 1
            if task_polls[tid] == 1:
                return httpx.Response(200, json={"task_id": tid, "status": "running"})
            return httpx.Response(200, json={"task_id": tid, "status": "succeeded", "result": {"ok": True}})

        if path == "/v1/kill-switch" and request.method == "POST":
            return httpx.Response(200, json={"active": body.get("active"), "scope": body.get("scope")})

        return httpx.Response(404, json={"detail": "not_found"})

    client = httpx.AsyncClient(
        base_url="https://cihaz.atolyehanem.com",
        transport=httpx.MockTransport(handler),
    )
    return client, calls


def test_device_gateway_safe_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("DG_ENABLED", "DG_DRY_RUN", "DG_BASE_URL", "DG_API_KEY", "DG_DEVICE_SERIAL", "DG_ACCOUNT_ID"):
        monkeypatch.delenv(var, raising=False)

    cfg = DeviceGatewayConfig.from_env()
    assert cfg.enabled is False
    assert cfg.dry_run is True
    assert cfg.is_configured is False
    assert cfg.is_active is False

    pub = cfg.public_dict()
    assert "api_key" not in pub
    assert "webhook_secret" not in pub
    assert pub["has_api_key"] is False


@pytest.mark.asyncio
async def test_client_auth_and_task_polling() -> None:
    http_client, calls = _make_mock_gateway()
    try:
        bad_client = DeviceGatewayClient(
            base_url="https://cihaz.atolyehanem.com",
            api_key="wrong-key",
            client=http_client,
        )
        with pytest.raises(DeviceGatewayError) as exc_info:
            await bad_client.list_devices()
        assert exc_info.value.status_code == 401

        gw = DeviceGatewayClient(
            base_url="https://cihaz.atolyehanem.com",
            api_key="secret-test-key",
            client=http_client,
        )
        created = await gw.create_task(
            "TEL1",
            skill="mt5",
            action="open_order",
            params={"account_id": "acc-1", "symbol": "XAUUSD", "side": "BUY", "lot": 0.05, "sl": 2640.0, "tp": 2680.0},
            idempotency_key="mumcu-open-1",
            dry_run=True,
        )
        final = await gw.wait_task(created["task_id"], timeout_s=5.0, poll_interval_s=0.01)
        assert final["status"] == "succeeded"
        assert any(c["path"] == "/v1/devices/TEL1/tasks" and c["body"]["dry_run"] is True for c in calls)
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_autopilot_bridge_open_close_sl_and_panic(temp_db: DatabaseManager, sim_clock: SimClock) -> None:
    http_client, calls = _make_mock_gateway()
    gw_client = DeviceGatewayClient(
        base_url="https://cihaz.atolyehanem.com",
        api_key="secret-test-key",
        client=http_client,
    )
    cfg = DeviceGatewayConfig(
        enabled=True,
        dry_run=True,
        base_url="https://cihaz.atolyehanem.com",
        api_key="secret-test-key",
        device_serial="TEL1",
        account_id="acc-demo-1",
        poll_interval_s=0.05,
        close_on_sl_tp=False,
    )
    bridge = DeviceGatewayBridge(db=temp_db, config=cfg, client=gw_client)
    ap = PaperAutopilotEngine(
        db=temp_db,
        router=MarketDataRouter(),
        registry=StrategyRegistry(),
        clock=sim_clock,
        bridge=bridge,
    )
    try:
        sig = temp_db.record_signal(
            SignalRecord(
                signal_uid="sig-xau-101",
                symbol="XAUUSD",
                strategy_id="smc_fvg",
                strategy_name="SMC FVG",
                timeframe="15m",
                direction=Direction.BUY,
                entry_price=2650.0,
                stop_loss=2640.0,
                take_profit_1=2670.0,
                take_profit_2=2680.0,
                score=85,
                reason="Test",
                created_at=sim_clock.now(),
                zone_key="z-101",
            )
        )
        assert sig.id is not None

        # 1) Manuel sinyal -> open_order + lease + audit
        res = await ap.execute_signal_manual(sig.id, force=True, price_override=2650.0)
        assert res["ok"] is True
        trade_id = res["trade"]["id"]
        await bridge.wait_pending()

        lease_calls = [c for c in calls if c["path"] == "/v1/devices/TEL1/lease" and c["method"] == "POST"]
        task_calls = [c for c in calls if c["path"] == "/v1/devices/TEL1/tasks" and c["method"] == "POST"]
        assert len(lease_calls) == 1
        assert len(task_calls) == 1
        assert task_calls[0]["body"]["action"] == "open_order"
        assert task_calls[0]["body"]["dry_run"] is True
        assert task_calls[0]["body"]["params"]["account_id"] == "acc-demo-1"
        assert task_calls[0]["body"]["params"]["symbol"] == "XAUUSD"
        assert task_calls[0]["body"]["params"]["side"] == "BUY"
        assert task_calls[0]["body"]["idempotency_key"].startswith(f"mumcu-open-{trade_id}-")

        # 2) Manuel kapatma -> close_position (mevcut lease yeniden kullanılır)
        close_res = await ap.close_single_position(trade_id, reason="MANUAL_CLOSE", price_override=2660.0)
        assert close_res["ok"] is True
        await bridge.wait_pending()

        task_calls = [c for c in calls if c["path"] == "/v1/devices/TEL1/tasks" and c["method"] == "POST"]
        assert len(task_calls) == 2
        assert task_calls[1]["body"]["action"] == "close_position"
        assert task_calls[1]["body"]["idempotency_key"] == f"mumcu-close-{trade_id}-manual_close"
        # Lease süresi dolmadığı için ikinci lease çağrısı yapılmamalı
        assert len([c for c in calls if c["path"] == "/v1/devices/TEL1/lease" and c["method"] == "POST"]) == 1

        # 3) SL/TP kapanışında close_on_sl_tp=False ise ekstra close_position gitmemeli
        sig2 = temp_db.record_signal(
            SignalRecord(
                signal_uid="sig-eur-102",
                symbol="EURUSD",
                strategy_id="smc_fvg",
                strategy_name="SMC FVG",
                timeframe="15m",
                direction=Direction.BUY,
                entry_price=1.1000,
                stop_loss=1.0950,
                take_profit_1=1.1100,
                take_profit_2=1.1150,
                score=82,
                reason="Test 2",
                created_at=sim_clock.now(),
                zone_key="z-102",
            )
        )
        assert sig2.id is not None
        res2 = await ap.execute_signal_manual(sig2.id, force=True, price_override=1.1000)
        assert res2["ok"] is True
        await bridge.wait_pending()
        before_sl_count = len([c for c in calls if c["path"] == "/v1/devices/TEL1/tasks" and c["method"] == "POST"])

        closed_sl = ap.manage_symbol_on_tick("EURUSD", 1.0940)
        assert len(closed_sl) == 1
        assert closed_sl[0].exit_reason == "SL_HIT"
        await bridge.wait_pending()
        after_sl_count = len([c for c in calls if c["path"] == "/v1/devices/TEL1/tasks" and c["method"] == "POST"])
        assert after_sl_count == before_sl_count

        # 4) Panic close -> kill-switch aktif edilmeli
        panic = await ap.panic_close_all()
        assert panic["ok"] is True
        await bridge.wait_pending()
        ks_calls = [c for c in calls if c["path"] == "/v1/kill-switch"]
        assert len(ks_calls) == 1
        assert ks_calls[0]["body"] == {"active": True, "scope": "client"}

        # Audit loglarında BRIDGE kayıtları bulunmalı
        audits = temp_db.get_audit_events(limit=50)
        event_types = {a["event_type"] for a in audits if a["category"] == "BRIDGE"}
        assert "BRIDGE_OPEN_SENT" in event_types
        assert "BRIDGE_OPEN_OK" in event_types
        assert "BRIDGE_CLOSE_OK" in event_types
        assert "BRIDGE_KILL_SWITCH" in event_types
    finally:
        await bridge.aclose()
        await http_client.aclose()


def test_bridge_rest_api_endpoints(temp_db: DatabaseManager, sim_clock: SimClock) -> None:
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    http_client, calls = _make_mock_gateway()
    gw_client = DeviceGatewayClient(
        base_url="https://cihaz.atolyehanem.com",
        api_key="secret-test-key",
        client=http_client,
    )
    app.state.ctx.bridge._base_config = DeviceGatewayConfig(
        enabled=False,
        dry_run=True,
        base_url="https://cihaz.atolyehanem.com",
        api_key="secret-test-key",
        device_serial="TEL1",
        account_id="acc-demo-1",
        poll_interval_s=0.05,
    )
    app.state.ctx.bridge._injected_client = gw_client
    app.state.ctx.bridge._client = gw_client

    with TestClient(app) as client:
        r_status = client.get("/api/v1/bridge/status?probe=true")
        assert r_status.status_code == 200
        st = r_status.json()
        assert st["enabled"] is False
        assert st["dry_run"] is True
        assert st["has_api_key"] is True
        assert "api_key" not in st
        assert st["reachable"] is True

        r_cfg = client.put(
            "/api/v1/bridge/config",
            json={"enabled": True, "dry_run": True, "device_serial": "TEL1", "account_id": "acc-demo-1"},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["active"] is True

        r_dev = client.get("/api/v1/bridge/devices")
        assert r_dev.status_code == 200
        assert r_dev.json()["devices"][0]["serial"] == "TEL1"

        r_pos = client.post("/api/v1/bridge/positions/read")
        assert r_pos.status_code == 200
        assert r_pos.json()["task"]["status"] == "succeeded"

        r_shot = client.get("/api/v1/bridge/screenshot")
        assert r_shot.status_code == 200
        assert r_shot.headers["content-type"] == "image/png"
        assert r_shot.content.startswith(b"\x89PNG")

        r_ks = client.post("/api/v1/bridge/kill-switch", json={"active": True, "scope": "client"})
        assert r_ks.status_code == 200
        assert r_ks.json()["status"]["kill_switch_active"] is True
        assert any(c["path"] == "/v1/kill-switch" for c in calls)
