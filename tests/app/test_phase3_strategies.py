"""Faz 3 testleri: Strateji otomatik keşfi, dinamik şema ve sıfır look-ahead doğrulaması."""

from __future__ import annotations

import pytest

from app.backend.common.types import Direction
from app.backend.engine.smc_causal import closed_only_bars
from app.backend.providers.csv_provider import CsvProvider
from app.backend.strategies.base import StrategyContext
from app.backend.strategies.registry import StrategyRegistry


def test_registry_discovers_strategies_and_skips_template():
    reg = StrategyRegistry()
    ids = reg.ids()
    core_ids = {
        "bos_fvg_retest",
        "ob_liquidity_sweep",
        "rsi2_ma200_dip",
        "smc_full_suite",
        "sweep_choch_reversal",
    }
    assert core_ids.issubset(set(ids))
    assert "_template" not in ids

    meta = reg.list_metadata()
    assert len(meta) == len(ids) and len(meta) >= 5
    for item in meta:
        assert item["id"]
        assert item["name"]
        assert len(item["fields"]) >= 3


@pytest.mark.asyncio
async def test_strategies_zero_lookahead_and_signals_on_eurusd():
    csv = CsvProvider()
    bars = await csv.fetch_bars("EURUSD", timeframe="15m", limit=350)
    assert len(bars) == 350

    reg = StrategyRegistry()
    strategies = reg.list_all()

    # 1. Açık mum (is_open=True) eklenince karar değişmemeli
    prefix = bars[:200]
    fake_open = bars[200].model_copy(update={"is_open": True, "high": bars[200].high + 0.5, "close": bars[200].close + 0.4})
    with_open = prefix + [fake_open]

    for strat in strategies:
        d1 = strat.evaluate(StrategyContext("EURUSD", "15m", closed_only_bars(prefix), live_price=prefix[-1].close))
        d2 = strat.evaluate(StrategyContext("EURUSD", "15m", closed_only_bars(with_open), live_price=prefix[-1].close))
        assert d1.setup == d2.setup
        assert d1.score == d2.score
        assert d1.stage_code == d2.stage_code
        assert d1.stop_loss == d2.stop_loss

    # 2. Gerçek veri üzerinde her strateji çalışıp geçerli kararlar ve overlay'ler üretmeli
    ready_counts = {s.id: 0 for s in strategies}
    for end_idx in range(120, len(bars), 5):
        window = bars[:end_idx]
        shared_cache = {}
        live = window[-1].close
        for strat in strategies:
            dec = strat.evaluate(
                StrategyContext("EURUSD", "15m", window, live_price=live, smc_cache=shared_cache)
            )
            assert 0 <= dec.score <= 100
            if dec.setup in (Direction.BUY, Direction.SELL):
                ready_counts[strat.id] += 1
                assert dec.stop_loss is not None
                assert dec.take_profit_1 is not None

    # En az 2 strateji 350 mum içinde hazır kurulum bulmalı
    assert sum(1 for c in ready_counts.values() if c > 0) >= 2
