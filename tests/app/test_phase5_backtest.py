"""Faz 5 testleri: Backtest muhasebe doğruluğu, determinizm ve çoklu strateji karşılaştırması."""

from __future__ import annotations

import pytest

from app.backend.common.types import BacktestRequest
from app.backend.engine.backtest import BacktestEngine
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.registry import StrategyRegistry


@pytest.mark.asyncio
async def test_backtest_multi_strategy_accounting_and_determinism(temp_db):
    router = MarketDataRouter()
    registry = StrategyRegistry()
    engine = BacktestEngine(router=router, registry=registry, db=temp_db)

    req = BacktestRequest(
        symbol="EURUSD",
        timeframe="15m",
        strategy_ids=["bos_fvg_retest", "ob_liquidity_sweep", "sweep_choch_reversal"],
        source="csv",
        limit=260,
        initial_balance=50000.0,
        risk_pct=1.0,
        commission_bps=1.0,
        slippage_pips=0.5,
    )

    r1 = await engine.run(req)
    r2 = await engine.run(req)

    assert r1["bars_count"] == 260
    assert len(r1["results"]) == 3
    assert len(r1["comparison"]) == 3

    # 1. Muhasebe doğrulaması (V3): Σ PnL == final_balance - initial_balance
    for res in r1["results"]:
        sum_pnl = round(sum(t["pnl"] for t in res["trades"]), 2)
        diff = round(res["metrics"]["final_balance"] - res["metrics"]["initial_balance"], 2)
        assert abs(sum_pnl - diff) <= 0.05

    # 2. Determinizm doğrulaması (V8): aynı girdi birebir aynı sonuçları verir
    for a, b in zip(r1["results"], r2["results"]):
        assert a["metrics"] == b["metrics"]
        assert len(a["trades"]) == len(b["trades"])

    # 3. DB'ye kaydedildi ve okunabiliyor
    runs = temp_db.list_backtest_runs()
    assert len(runs) == 2
    loaded = temp_db.get_backtest_run(r1["run_id"])
    assert loaded is not None
    assert loaded["run_id"] == r1["run_id"]
