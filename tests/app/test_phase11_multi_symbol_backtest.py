"""Faz 11 Testleri: Çoklu Parite Backtest Motoru ve Strateji Varsayılanları API Akışı."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backend.common.clock import SimClock
from app.backend.common.types import BacktestRequest, OHLCVBar
from app.backend.engine.backtest import BacktestEngine
from app.backend.main import create_app
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry


def _synthetic_bars(symbol: str, n: int = 260, base_price: float = 2000.0, step: float = 4.0) -> list[OHLCVBar]:
    start = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)
    bars: list[OHLCVBar] = []
    px = base_price
    for i in range(n):
        delta = math.sin(i * 0.25) * step + math.cos(i * 0.09) * (step * 0.6)
        o = px
        c = max(0.1, px + delta)
        h = max(o, c) + step * 0.45
        l = min(o, c) - step * 0.45
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timeframe="1h",
                timestamp=start + timedelta(hours=i),
                open=o,
                high=h,
                low=l,
                close=c,
                volume=500.0,
            )
        )
        px = c
    return bars


@pytest.mark.asyncio
async def test_multi_symbol_backtest_aggregation_and_db_roundtrip(tmp_path: Path, monkeypatch):
    clock = SimClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    db = DatabaseManager(db_path=tmp_path / "multi_bt.db", clock=clock)
    router = MarketDataRouter()
    registry = StrategyRegistry()
    engine = BacktestEngine(router=router, registry=registry, db=db)

    bars_by_sym = {
        "XAUUSD": _synthetic_bars("XAUUSD", n=280, base_price=2300.0, step=5.0),
        "EURUSD": _synthetic_bars("EURUSD", n=280, base_price=1.0800, step=0.0025),
    }

    async def fake_get_bars(symbol: str, timeframe: str = "1h", limit: int = 500, **kwargs):
        sym = symbol.upper()
        return bars_by_sym.get(sym, []), "synthetic"

    monkeypatch.setattr(router, "get_bars", fake_get_bars)

    req = BacktestRequest(
        symbol="XAUUSD",
        symbols=["XAUUSD", "EURUSD"],
        timeframe="1h",
        timeframe_mode="fixed",
        strategy_ids=["bos_fvg_retest", "sinyalci_mumcu_sweep_choch"],
        source="auto",
        limit=280,
        use_news_shield=False,
        use_calendar_shield=False,
    )
    res = await engine.run(req)

    assert res["is_multi_symbol"] is True
    assert res["symbols"] == ["XAUUSD", "EURUSD"]
    assert res["primary_symbol"] == "XAUUSD"
    assert len(res["results"]) == 2

    for strat_res in res["results"]:
        sbs = strat_res.get("symbol_breakdown")
        assert sbs is not None and len(sbs) == 2
        assert [sb["symbol"] for sb in sbs] == ["XAUUSD", "EURUSD"]
        sum_trades = sum(sb["metrics"]["total_trades"] for sb in sbs)
        assert strat_res["metrics"]["total_trades"] == sum_trades
        assert len(strat_res["trades"]) == sum_trades
        # İşlemler kronolojik sıralı ve ardışık id'li olmalı
        exit_times = [t["exit_time"] for t in strat_res["trades"]]
        assert exit_times == sorted(exit_times)
        assert [t["id"] for t in strat_res["trades"]] == list(range(1, sum_trades + 1))

    # DB kayıt & geri okuma tutarlılığı
    saved = db.get_backtest_run(res["run_id"])
    assert saved is not None
    assert saved["is_multi_symbol"] is True
    assert saved["symbols"] == ["XAUUSD", "EURUSD"]


@pytest.mark.asyncio
async def test_multi_symbol_backtest_tolerates_single_missing_symbol(tmp_path: Path, monkeypatch):
    clock = SimClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    db = DatabaseManager(db_path=tmp_path / "partial_bt.db", clock=clock)
    router = MarketDataRouter()
    registry = StrategyRegistry()
    engine = BacktestEngine(router=router, registry=registry, db=db)

    xau_bars = _synthetic_bars("XAUUSD", n=240, base_price=2300.0, step=5.0)

    async def fake_get_bars(symbol: str, timeframe: str = "1h", limit: int = 500, **kwargs):
        if symbol.upper() == "XAUUSD":
            return xau_bars, "synthetic"
        return [], "synthetic"

    monkeypatch.setattr(router, "get_bars", fake_get_bars)

    req = BacktestRequest(
        symbol="XAUUSD",
        symbols=["XAUUSD", "EMPTYPAIR"],
        timeframe="1h",
        timeframe_mode="fixed",
        strategy_ids=["bos_fvg_retest"],
        source="auto",
        limit=240,
        use_news_shield=False,
        use_calendar_shield=False,
    )
    res = await engine.run(req)
    assert res["is_multi_symbol"] is True
    sbs = res["results"][0]["symbol_breakdown"]
    empty_sb = next(sb for sb in sbs if sb["symbol"] == "EMPTYPAIR")
    assert empty_sb["warning"] is not None
    assert empty_sb["metrics"]["total_trades"] == 0


def test_api_strategy_defaults_save_and_reset_roundtrip(tmp_path: Path):
    clock = SimClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    db = DatabaseManager(db_path=tmp_path / "defaults_api.db", clock=clock)
    app = create_app(db=db, clock=clock, enable_background=False)

    with TestClient(app) as client:
        # 1. Backtest sayfasından varsayılan TF + parametre kaydetme
        r_upd = client.put(
            "/api/v1/strategies/sinyalci_mumcu_sweep_choch/settings",
            json={
                "default_timeframe": "4h",
                "params": {"r_min_atr": 1.2, "r_max_atr": 5.0},
            },
        )
        assert r_upd.status_code == 200
        st = r_upd.json()["strategy"]
        assert st["default_timeframe"] == "4h"
        assert st["current_params"]["r_min_atr"] == 1.2
        assert st["current_params"]["r_max_atr"] == 5.0

        # 2. GET /api/v1/strategies yeni varsayılanları tüm sekmelere yansıtmalı
        r_list = client.get("/api/v1/strategies")
        assert r_list.status_code == 200
        found = next(s for s in r_list.json()["strategies"] if s["id"] == "sinyalci_mumcu_sweep_choch")
        assert found["default_timeframe"] == "4h"
        assert found["current_params"]["r_max_atr"] == 5.0

        # 3. Fabrika varsayılanlarına sıfırlama
        r_rst = client.post("/api/v1/strategies/sinyalci_mumcu_sweep_choch/reset-defaults")
        assert r_rst.status_code == 200
        rst = r_rst.json()["strategy"]
        assert rst["default_timeframe"] == "1h"
        assert rst["current_params"]["r_max_atr"] == 4.5
