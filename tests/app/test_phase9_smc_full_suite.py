"""Faz 9 testleri: SMC Full Suite (joshyattridge/smart-money-concepts tam 8 gösterge stratejisi)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.backend.common.types import BacktestRequest, Direction
from app.backend.engine.backtest import _CausalPrecomputeCache, _simulate_single_strategy
from app.backend.engine.smc_causal import (
    build_smc_confluence_overlay_lines,
    closed_only_bars,
    is_in_smc_session_utc,
)
from app.backend.main import create_app
from app.backend.providers.csv_provider import CsvProvider
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.base import StrategyContext
from app.backend.strategies.registry import StrategyRegistry
from app.backend.strategies.smc_full_suite import SmcFullSuiteStrategy


def test_smc_full_suite_metadata_and_required_indicators():
    reg = StrategyRegistry()
    strat = reg.get("smc_full_suite")
    assert strat is not None
    assert strat.__class__.__name__ == "SmcFullSuiteStrategy"

    meta = strat.metadata()
    assert meta["id"] == "smc_full_suite"
    assert meta["category"] == "SMC Tam Paket"
    expected_indicators = {
        "swing_highs_lows",
        "bos_choch",
        "ob",
        "fvg",
        "liquidity",
        "retracements",
        "previous_high_low",
        "sessions",
    }
    assert set(meta["required_indicators"]) == expected_indicators
    field_names = {f["name"] for f in meta["fields"]}
    assert {"swing_length", "poi_mode", "join_consecutive_fvg", "min_retracement_pct", "htf_timeframe", "session_filter"} <= field_names


def test_smc_session_utc_windows_match_repo():
    from datetime import datetime, timezone

    assert is_in_smc_session_utc(datetime(2026, 6, 15, 7, 30, tzinfo=timezone.utc), "London open kill zone") is True
    assert is_in_smc_session_utc(datetime(2026, 6, 15, 12, 30, tzinfo=timezone.utc), "New York kill zone") is True
    assert is_in_smc_session_utc(datetime(2026, 6, 15, 12, 30, tzinfo=timezone.utc), "Killzones") is True
    assert is_in_smc_session_utc(datetime(2026, 6, 15, 22, 30, tzinfo=timezone.utc), "Killzones") is False
    assert is_in_smc_session_utc(datetime(2026, 6, 15, 22, 30, tzinfo=timezone.utc), "Sydney") is True
    assert is_in_smc_session_utc(datetime(2026, 6, 15, 22, 30, tzinfo=timezone.utc), "All") is True


@pytest.mark.asyncio
async def test_smc_full_suite_zero_lookahead_and_signals_on_eurusd():
    csv = CsvProvider()
    bars = await csv.fetch_bars("EURUSD", timeframe="15m", limit=600)
    assert len(bars) >= 500

    strat = SmcFullSuiteStrategy()

    # 1. Açık mum (is_open=True) eklenince karar kesinlikle değişmemeli
    prefix = bars[:260]
    fake_open = bars[260].model_copy(
        update={"is_open": True, "high": bars[260].high + 0.2, "low": bars[260].low - 0.2, "close": bars[260].close + 0.15}
    )
    d1 = strat.evaluate(StrategyContext("EURUSD", "15m", closed_only_bars(prefix), live_price=prefix[-1].close))
    d2 = strat.evaluate(StrategyContext("EURUSD", "15m", closed_only_bars(prefix + [fake_open]), live_price=prefix[-1].close))
    assert d1.setup == d2.setup
    assert d1.score == d2.score
    assert d1.stage_code == d2.stage_code
    assert d1.stop_loss == d2.stop_loss

    # 2. Gerçek EURUSD verisi üzerinde sinyal ve overlay çizgileri üretmeli
    lines = build_smc_confluence_overlay_lines(bars[:300], htf_timeframe="1D", swing_length=5)
    line_ids = {ln["id"] for ln in lines}
    assert "smc_prev_high_1D" in line_ids
    assert "smc_prev_low_1D" in line_ids

    ready_count = 0
    for end_idx in range(140, len(bars), 5):
        win = bars[:end_idx]
        dec = strat.evaluate(StrategyContext("EURUSD", "15m", win, live_price=win[-1].close))
        assert 0 <= dec.score <= 100
        assert len(dec.checklist) >= 1
        if dec.setup in (Direction.BUY, Direction.SELL):
            ready_count += 1
            assert dec.stop_loss is not None
            assert dec.take_profit_1 is not None
            assert dec.take_profit_2 is not None
            if dec.setup == Direction.BUY:
                assert dec.stop_loss < dec.entry_price < dec.take_profit_1
            else:
                assert dec.take_profit_1 < dec.entry_price < dec.stop_loss

    assert ready_count >= 1


@pytest.mark.asyncio
async def test_smc_full_suite_causal_backtest_engine():
    csv = CsvProvider()
    bars = await csv.fetch_bars("EURUSD", timeframe="15m", limit=1500)
    assert len(bars) >= 1000

    strat = SmcFullSuiteStrategy()
    req = BacktestRequest(
        symbol="EURUSD",
        timeframe="15m",
        strategy_ids=["smc_full_suite"],
        source="csv",
        csv_name="EURUSD_15M.csv",
        use_calendar_shield=False,
        use_news_shield=False,
        initial_balance=50000.0,
    )
    cache = _CausalPrecomputeCache(bars)
    res = _simulate_single_strategy(bars, strat, req, strat.params_model().model_dump(), cache)
    assert res["strategy_id"] == "smc_full_suite"
    assert res["metrics"]["total_trades"] >= 1
    assert len(res["equity_curve"]) >= 2

    # Killzone filtresi açıkken trade sayısı filtreli olmalı ve hatasız çalışmalı
    kz_params = {**strat.params_model().model_dump(), "session_filter": "Killzones"}
    res_kz = _simulate_single_strategy(bars, strat, req, kz_params, cache)
    assert res_kz["metrics"]["total_trades"] <= res["metrics"]["total_trades"]

    # Sıfır look-ahead gelecek mutasyonu testi: son 200 bar bozulunca ilk 1000 bardaki işlemler değişmemeli
    split_ts = int(bars[1000].timestamp.timestamp())
    mutated = list(bars)
    for k in range(1200, len(mutated)):
        b = mutated[k]
        mutated[k] = b.model_copy(
            update={"open": b.open * 1.4, "high": b.high * 1.5, "low": b.low * 1.3, "close": b.close * 1.45}
        )
    res_mut = _simulate_single_strategy(
        mutated, strat, req, strat.params_model().model_dump(), _CausalPrecomputeCache(mutated)
    )
    early_orig = [(t["entry_time"], t["direction"], t["entry_price"], t["stop_loss"]) for t in res["trades"] if t["entry_time"] < split_ts]
    early_mut = [(t["entry_time"], t["direction"], t["entry_price"], t["stop_loss"]) for t in res_mut["trades"] if t["entry_time"] < split_ts]
    assert early_orig == early_mut


def test_smc_full_suite_api_end_to_end(tmp_path):
    db = DatabaseManager(db_path=tmp_path / "smc_full_suite_api.db")
    app = create_app(db=db, enable_background=False)

    with TestClient(app) as client:
        st = client.get("/api/v1/strategies")
        assert st.status_code == 200
        ids = [s["id"] for s in st.json()["strategies"]]
        assert "smc_full_suite" in ids

        upd = client.put(
            "/api/v1/strategies/smc_full_suite/params",
            json={"swing_length": 6, "min_retracement_pct": 55.0, "htf_timeframe": "4h"},
        )
        assert upd.status_code == 200
        assert upd.json()["params"]["swing_length"] == 6
        assert upd.json()["params"]["htf_timeframe"] == "4h"

        bt = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "EURUSD",
                "timeframe": "15m",
                "strategy_ids": ["smc_full_suite", "bos_fvg_retest"],
                "source": "csv",
                "csv_name": "EURUSD_15M.csv",
                "limit": 800,
                "initial_balance": 50000.0,
                "use_calendar_shield": False,
                "use_news_shield": False,
            },
        )
        assert bt.status_code == 200
        payload = bt.json()
        assert len(payload["comparison"]) == 2
        comp_ids = {c["strategy_id"] for c in payload["comparison"]}
        assert comp_ids == {"smc_full_suite", "bos_fvg_retest"}
        assert "indicator_lines" in payload["overlays"]
