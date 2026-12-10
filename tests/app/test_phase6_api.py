"""Faz 6 testleri: FastAPI REST uç noktaları ve WebSocket bağlantısı."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.backend.main import create_app


def test_api_health_watchlist_strategies_autopilot_and_ws(temp_db, sim_clock):
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    with TestClient(app) as client:
        # 1. Health
        r = client.get("/api/v1/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["strategies_count"] >= 5

        # 2. Watchlist CRUD
        wl = client.get("/api/v1/watchlist").json()
        assert "XAUUSD" in wl["symbols"]
        assert "EURUSD" in wl["symbols"]

        add_r = client.post("/api/v1/watchlist/add", json={"symbol": "MSFT"})
        assert add_r.status_code == 200
        assert "MSFT" in add_r.json()["symbols"]

        del_r = client.delete("/api/v1/watchlist/MSFT")
        assert del_r.status_code == 200
        assert "MSFT" not in del_r.json()["symbols"]

        # 3. Strategies + dinamik parametre güncelleme
        strats = client.get("/api/v1/strategies").json()["strategies"]
        assert len(strats) >= 5
        upd = client.put("/api/v1/strategies/bos_fvg_retest/params", json={"swing_length": 7})
        assert upd.status_code == 200
        assert upd.json()["params"]["swing_length"] == 7

        # 4. Otopilot toggle + özet
        s0 = client.get("/api/v1/autopilot/summary").json()
        assert s0["autopilot_enabled"] is False
        s1 = client.post("/api/v1/autopilot/toggle", json={"enabled": True}).json()
        assert s1["autopilot_enabled"] is True

        # 5. Backtest CSV koşumu
        bt = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "EURUSD",
                "timeframe": "15m",
                "strategy_ids": ["bos_fvg_retest"],
                "source": "csv",
                "limit": 150,
            },
        )
        assert bt.status_code == 200
        bt_data = bt.json()
        assert bt_data["bars_count"] == 150
        assert len(bt_data["results"]) == 1

        # 6. WebSocket /ws hello mesajı
        with client.websocket_connect("/ws") as ws:
            msg = ws.receive_json()
            assert msg["event"] == "hello"
            assert "summary" in msg["data"]
