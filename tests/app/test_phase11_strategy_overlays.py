"""Faz 11 testleri: Strateji-odaklı Canlı Grafik Gösterge Sözleşmesi (build_overlays & layers_meta)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.backend.common.types import Direction, OHLCVBar, StrategyDecision
from app.backend.providers.csv_provider import CsvProvider
from app.backend.strategies.base import BaseStrategy, StrategyContext
from app.backend.strategies.bos_fvg_retest import BosFvgRetestStrategy
from app.backend.strategies.ob_liquidity import ObLiquidityStrategy
from app.backend.strategies.rsi2_ma200 import Rsi2Ma200DipStrategy
from app.backend.strategies.sinyalci_mumcu_sweep_choch import SinyalciMumcuSweepChochStrategy
from app.backend.strategies.smc_full_suite import SmcFullSuiteStrategy
from app.backend.strategies.sweep_choch import SweepChochReversalStrategy
from tests.app.test_phase10_sinyalci_mumcu_live import _build_synthetic_bull_sweep_choch_bars


@pytest.mark.asyncio
async def test_bos_fvg_and_ob_liquidity_only_emit_their_own_layers():
    bars = await CsvProvider().fetch_bars("EURUSD", timeframe="15m", limit=260)
    live = bars[-1].close

    # 1. BOS/CHoCH + FVG Retest (özel swing_length=8 parametresiyle)
    bos_strat = BosFvgRetestStrategy()
    ctx_bos = StrategyContext(
        symbol="EURUSD",
        timeframe="15m",
        bars=bars,
        live_price=live,
        params={"swing_length": 8},
    )
    dec_bos = bos_strat.evaluate(ctx_bos)
    ov_bos = bos_strat.build_overlays(ctx_bos, dec_bos)
    bos_keys = [m["key"] for m in ov_bos["layers_meta"]]
    assert bos_keys == ["bos", "fvg", "swings"]
    assert ov_bos["obs"] == []
    assert ov_bos["liquidity"] == []
    assert ov_bos["indicator_lines"] == []
    assert any(m["label"] == "Swing (8)" and m["default_visible"] is False for m in ov_bos["layers_meta"])

    # 2. Order Block + Liquidity
    ob_strat = ObLiquidityStrategy()
    ctx_ob = StrategyContext(
        symbol="EURUSD",
        timeframe="15m",
        bars=bars,
        live_price=live,
        params={"swing_length": 6},
    )
    dec_ob = ob_strat.evaluate(ctx_ob)
    ov_ob = ob_strat.build_overlays(ctx_ob, dec_ob)
    ob_keys = [m["key"] for m in ov_ob["layers_meta"]]
    assert ob_keys == ["ob", "liquidity", "swings"]
    assert ov_ob["fvgs"] == []
    assert ov_ob["bos_choch"] == []
    assert ov_ob["indicator_lines"] == []
    assert any(m["label"] == "Swing (6)" for m in ov_ob["layers_meta"])


def test_sinyalci_mumcu_emits_exact_paket_a_anatomy_without_ob():
    bars = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=True)
    strat = SinyalciMumcuSweepChochStrategy()
    ctx = StrategyContext(symbol="XAUUSD", timeframe="1h", bars=bars, live_price=bars[-1].close)
    dec = strat.evaluate(ctx)
    ov = strat.build_overlays(ctx, dec)

    assert dec.setup == Direction.BUY
    assert ov["obs"] == []
    assert ov["indicator_lines"] == []
    assert ov["suppress_setup_zone_box"] is True
    assert [m["key"] for m in ov["layers_meta"]] == ["liquidity", "bos", "fvg", "markers", "swings"]

    # Kendi Paket A nesneleri primary olarak üretilmeli
    assert any(l["label"] == "SSL Sweep" and l["role"] == "primary" for l in ov["liquidity"])
    assert any(b["label"] == "CHoCH+" and b["role"] == "primary" for b in ov["bos_choch"])
    assert any(f["label"] == "SM Bacak FVG" and f["role"] == "primary" for f in ov["fvgs"])
    assert any(mk["text"] == "SWEEP" for mk in ov["markers"])


def test_sweep_choch_reversal_emits_no_ob_and_respects_swing_k():
    bars = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=True)
    strat = SweepChochReversalStrategy()
    ctx = StrategyContext(
        symbol="XAUUSD",
        timeframe="1h",
        bars=bars,
        live_price=bars[-1].close,
        params={"swing_k": 2},
    )
    dec = strat.evaluate(ctx)
    ov = strat.build_overlays(ctx, dec)

    assert ov["obs"] == []
    assert ov["indicator_lines"] == []
    assert [m["key"] for m in ov["layers_meta"]] == ["liquidity", "bos", "fvg", "markers", "swings"]
    assert any(m["label"] == "Swing k=2" and m["default_visible"] is False for m in ov["layers_meta"])


def test_rsi2_ma200_emits_zero_smc_boxes_only_ma_and_rsi_markers():
    base = datetime(2026, 1, 5, 10, 0, tzinfo=timezone.utc)
    bars: list[OHLCVBar] = []
    for i in range(225):
        p = 2000.0 + i * 2.0
        if i == 222:
            p = 2425.0
        elif i == 223:
            p = 2395.0
        elif i == 224:
            p = 2360.0  # 200MA üstü sert dip -> RSI(2) < 10
        bars.append(
            OHLCVBar(
                symbol="XAUUSD",
                timeframe="1d",
                timestamp=base + timedelta(days=i),
                open=p - 2.0,
                high=p + 5.0,
                low=p - 5.0,
                close=p,
                volume=100.0,
            )
        )

    strat = Rsi2Ma200DipStrategy()
    ctx = StrategyContext(symbol="XAUUSD", timeframe="1d", bars=bars, live_price=bars[-1].close)
    dec = strat.evaluate(ctx)
    ov = strat.build_overlays(ctx, dec)

    assert ov["fvgs"] == []
    assert ov["obs"] == []
    assert ov["bos_choch"] == []
    assert ov["liquidity"] == []
    assert ov["swings"] == []
    assert ov["suppress_setup_zone_box"] is True
    assert [m["key"] for m in ov["layers_meta"]] == ["indicators", "markers"]
    assert len(ov["indicator_lines"]) == 2
    assert len(ov["markers"]) >= 1


@pytest.mark.asyncio
async def test_smc_full_suite_respects_poi_mode_ob_only():
    bars = await CsvProvider().fetch_bars("EURUSD", timeframe="15m", limit=260)
    strat = SmcFullSuiteStrategy()
    ctx = StrategyContext(
        symbol="EURUSD",
        timeframe="15m",
        bars=bars,
        live_price=bars[-1].close,
        params={"poi_mode": "ob_only", "swing_length": 7, "htf_timeframe": "4h"},
    )
    dec = strat.evaluate(ctx)
    ov = strat.build_overlays(ctx, dec)

    keys = [m["key"] for m in ov["layers_meta"]]
    assert "fvg" not in keys
    assert ov["fvgs"] == []
    assert "ob" in keys and "bos" in keys and "indicators" in keys
    assert any(m["label"] == "HTF 4h" for m in ov["layers_meta"])


def test_custom_strategy_fallback_does_not_leak_unrelated_smc_layers():
    class _MinimalCustom(BaseStrategy):
        id = "custom_atr_only"
        name = "ATR Only"
        required_indicators = ["atr_14"]

        def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
            )

    bars = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=True)
    strat = _MinimalCustom()
    ctx = StrategyContext(symbol="XAUUSD", timeframe="1h", bars=bars, live_price=bars[-1].close)
    dec = strat.evaluate(ctx)
    ov = strat.build_overlays(ctx, dec)

    assert ov["fvgs"] == []
    assert ov["obs"] == []
    assert ov["bos_choch"] == []
    assert ov["liquidity"] == []
    assert ov["swings"] == []
    assert ov["layers_meta"] == []
