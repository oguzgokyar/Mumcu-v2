"""Sweep + CISD Retest strateji modülü birim, overlay, sıfır look-ahead ve O(N) backtest parite testleri."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from app.backend.common.types import BacktestRequest, Direction, OHLCVBar
from app.backend.engine.backtest import _CausalPrecomputeCache, _make_causal_signal_fn
from app.backend.strategies.base import StrategyContext
from app.backend.strategies.registry import StrategyRegistry
from app.backend.strategies.sweep_cisd_retest import (
    SweepCisdRetestParams,
    SweepCisdRetestStrategy,
)


def _m15_bar(
    idx: int,
    o: float,
    h: float,
    l: float,
    c: float,
    *,
    symbol: str = "XAUUSD",
    start: datetime | None = None,
) -> OHLCVBar:
    base = start or datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    return OHLCVBar(
        symbol=symbol,
        timeframe="15m",
        timestamp=base + timedelta(minutes=15 * idx),
        open=o,
        high=max(h, o, c),
        low=min(l, o, c),
        close=c,
        volume=500.0,
    )


def _build_chart_like_bear_cisd_series() -> list[OHLCVBar]:
    """
    14 Aralık 2026 XAUUSD 15m grafik kurulumunu birebir temsil eden deterministik seri:
    - idx=12: Dış ana Swing Low (External SSL @ 3683.62)
    - idx=38: İç sabah Swing Low (Internal SSL @ 3700.00 — sonrası BOS/Trail referansı)
    - idx=41: İç sabah Swing High (BSL @ 3715.30, confirmed_idx=43)
    - idx=46 (10:00): Yeşil manipülasyon/sweep mumu (O=3710.20, H=3715.95, L=3707.66, C=3715.10)
    - idx=47 (10:15): Sert kırmızı Bearish Engulfing / CISD mumu (O=3715.15, H=3715.30, L=3703.65, C=3705.80 < 3707.66)
    - idx=48 (10:30): OB alt sınırı (3707.66) fitil retest & reddi mumu (O=3705.80, H=3708.25, L=3701.90, C=3705.40)
    - idx=49 (10:45): Devam mumu (O=3705.40, H=3707.90, L=3701.30, C=3701.65)
    - idx=50 (11:00): İç 3700.00 desteğini kıran BOS mumu (O=3701.60, H=3705.02, L=3692.50, C=3694.85) -> Trail SL = 3705.02
    """
    bars: list[OHLCVBar] = []
    for i in range(46):
        mid = 3710.0 + 3.0 * math.sin(i * 0.35)
        bars.append(_m15_bar(i, mid - 1.5, mid + 3.5, mid - 3.5, mid + 1.5))

    # Dış ana Swing Low @ idx=12 (3683.62) — sonrasında kırılmamış kalmalı
    bars[10] = _m15_bar(10, 3698.0, 3700.0, 3690.0, 3691.0)
    bars[11] = _m15_bar(11, 3691.0, 3693.0, 3686.0, 3687.0)
    bars[12] = _m15_bar(12, 3687.0, 3692.0, 3683.62, 3690.5)
    bars[13] = _m15_bar(13, 3690.5, 3698.0, 3688.0, 3697.0)
    bars[14] = _m15_bar(14, 3697.0, 3706.0, 3695.0, 3705.0)

    # idx 15..37 arası hiçbiri 3683.62 altına inmez (3702-3725 bandı)
    for i in range(15, 36):
        mid = 3716.0 + 2.5 * math.sin(i * 0.4)
        bars[i] = _m15_bar(i, mid - 1.2, mid + 3.2, mid - 3.2, mid + 1.2)

    # İç Swing Low @ idx=38 (3700.00)
    bars[36] = _m15_bar(36, 3708.0, 3709.5, 3703.0, 3704.0)
    bars[37] = _m15_bar(37, 3704.0, 3705.5, 3701.2, 3702.0)
    bars[38] = _m15_bar(38, 3702.0, 3711.5, 3700.00, 3710.8)
    bars[39] = _m15_bar(39, 3710.8, 3713.0, 3705.0, 3709.0)
    bars[40] = _m15_bar(40, 3709.0, 3713.5, 3706.0, 3711.0)

    # İç Swing High (BSL) @ idx=41 (3715.30), confirmed_idx=43
    bars[41] = _m15_bar(41, 3711.0, 3715.30, 3708.5, 3710.5)
    bars[42] = _m15_bar(42, 3710.5, 3713.0, 3705.0, 3706.5)
    bars[43] = _m15_bar(43, 3706.5, 3710.8, 3704.8, 3708.5)
    bars[44] = _m15_bar(44, 3708.5, 3711.0, 3705.5, 3708.3)
    bars[45] = _m15_bar(45, 3708.3, 3713.2, 3707.3, 3710.2)

    # idx=46 (10:00): BSL Sweep (3715.95 > 3715.30, close=3715.10)
    bars.append(_m15_bar(46, 3710.20, 3715.95, 3707.66, 3715.10))
    # idx=47 (10:15): CISD Bearish Engulfing (close=3705.80 < 3707.66)
    bars.append(_m15_bar(47, 3715.15, 3715.30, 3703.65, 3705.80))
    # idx=48 (10:30): OB Low (3707.66) Retest & Rejection (high=3708.25 >= 3707.66, close=3705.40)
    bars.append(_m15_bar(48, 3705.80, 3708.25, 3701.90, 3705.40))
    # idx=49 (10:45): İkinci temas (artık ilk retest tüketildiği için yeni sinyal üretmemeli)
    bars.append(_m15_bar(49, 3705.40, 3707.90, 3701.30, 3701.65))
    # idx=50 (11:00): İç 3700.00 desteğini kıran BOS impuls mumu (high=3705.02 -> Trail SL)
    bars.append(_m15_bar(50, 3701.60, 3705.02, 3692.50, 3694.85))

    return bars


def test_registry_discovers_sweep_cisd_retest_as_builtin():
    reg = StrategyRegistry()
    assert "sweep_cisd_retest" in reg.ids()
    entry = reg.get_entry("sweep_cisd_retest")
    assert entry is not None and entry.is_builtin is True
    meta = entry.instance.metadata()
    assert meta["name"] == "Sweep + CISD Retest"
    assert meta["recommended_timeframe"] == "15m"
    assert meta["defaults"]["entry_mode"] == "retest"
    assert meta["defaults"]["target_mode"] == "liquidity"


def test_bear_sweep_cisd_retest_anatomy_and_overlays():
    strat = SweepCisdRetestStrategy()
    series = _build_chart_like_bear_cisd_series()

    # 1. CISD kapanış mumunda (idx=47, 10:15): retest modunda WAIT_ZONE (55 puan) olmalı
    bars_cisd = series[:48]
    dec_wait = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_cisd, live_price=bars_cisd[-1].close)
    )
    assert dec_wait.setup == Direction.NONE
    assert dec_wait.stage_code == "WAIT_ZONE"
    assert dec_wait.score == 55
    assert dec_wait.zone_bottom == pytest.approx(3707.66)
    assert dec_wait.zone_top == pytest.approx(3715.95)

    # Aynı mumda cisd_confirm modunda doğrudan SELL READY olmalı
    dec_confirm = strat.evaluate(
        StrategyContext(
            "XAUUSD",
            "15m",
            bars_cisd,
            live_price=bars_cisd[-1].close,
            params={"entry_mode": "cisd_confirm"},
        )
    )
    assert dec_confirm.setup == Direction.SELL
    assert dec_confirm.stage_code == "READY"
    assert dec_confirm.score == 90

    # 2. Retest mumunda (idx=48, 10:30): hem OB içi canlı fiyatta (3707.66) hem kapanışta SELL READY!
    bars_retest = series[:49]
    dec_live_touch = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_retest, live_price=3707.66)
    )
    assert dec_live_touch.setup == Direction.SELL
    assert dec_live_touch.stage_code == "READY"
    assert dec_live_touch.score == 90
    assert dec_live_touch.stop_loss is not None and dec_live_touch.stop_loss > 3715.95
    # Dış SSL hedefi (3683.62 - tp_buffer) seçilmeli (iç 3700.00 dibi <1.8R olduğu için atlanmalı!)
    assert dec_live_touch.take_profit_1 is not None
    assert 3682.5 < dec_live_touch.take_profit_1 < 3683.62

    dec_bar_close = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_retest, live_price=bars_retest[-1].close)
    )
    assert dec_bar_close.setup == Direction.SELL
    assert dec_bar_close.stage_code == "READY"

    # 3. Bir sonraki mumda (idx=49, 10:45): ilk retest tüketildiği için tekrar sinyal üretmemeli
    bars_after = series[:50]
    dec_used = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_after, live_price=bars_after[-1].close)
    )
    assert dec_used.setup == Direction.NONE
    assert dec_used.stage_code == "WAIT_ZONE"

    # 4. BOS mumu sonrası (idx=50, 11:00): Overlay'de 3 ışın da (BSL Sweep, Trail SL 3705.02, Hedef SSL 3683.62) görünmeli
    dec_bos = strat.evaluate(
        StrategyContext("XAUUSD", "15m", series, live_price=series[-1].close)
    )
    ov = strat.build_overlays(
        StrategyContext("XAUUSD", "15m", series, live_price=series[-1].close),
        dec_bos,
    )
    assert ov["fvgs"] == []
    assert ov["suppress_setup_zone_box"] is True
    assert [m["key"] for m in ov["layers_meta"]] == ["ob", "bos", "liquidity", "markers", "swings"]
    assert any(o["label"] == "CISD OB-" for o in ov["obs"])
    assert any(b["label"] == "CISD-" and b["price"] == pytest.approx(3707.66) for b in ov["bos_choch"])
    assert any(
        b["label"] == "Trail SL (BOS)" and b["price"] == pytest.approx(3705.02)
        for b in ov["bos_choch"]
    )
    assert any("Hedef SSL" in l["label"] for l in ov["liquidity"])


def test_zero_lookahead_and_o_n_backtest_exact_parity():
    """O(N) backtest sinyal fonksiyonu, her bar i için evaluate(bars[:i+1]) ile 0 sapma üretmelidir."""
    strat = SweepCisdRetestStrategy()
    bear_series = _build_chart_like_bear_cisd_series()

    # Devamına simetrik bir BULL Sweep + CISD + Retest kurulumu ekle (51..105)
    bars = list(bear_series)
    for i in range(51, 98):
        mid = 3695.0 + 2.8 * math.sin(i * 0.35)
        bars.append(_m15_bar(i, mid - 1.3, mid + 3.2, mid - 3.2, mid + 1.3))

    # Dış ana Swing High (External BSL @ 3728.00) @ idx=60
    bars[58] = _m15_bar(58, 3714.0, 3718.0, 3712.0, 3717.0)
    bars[59] = _m15_bar(59, 3717.0, 3723.0, 3716.0, 3722.0)
    bars[60] = _m15_bar(60, 3722.0, 3728.00, 3719.0, 3720.0)
    bars[61] = _m15_bar(61, 3720.0, 3722.0, 3714.0, 3715.0)
    bars[62] = _m15_bar(62, 3715.0, 3717.0, 3708.0, 3709.0)

    # İç Swing Low (SSL) @ idx=90 (3690.00), confirmed_idx=92
    bars[88] = _m15_bar(88, 3696.0, 3698.0, 3693.0, 3694.0)
    bars[89] = _m15_bar(89, 3694.0, 3695.5, 3691.5, 3692.0)
    bars[90] = _m15_bar(90, 3692.0, 3695.0, 3690.00, 3694.5)
    bars[91] = _m15_bar(91, 3694.5, 3698.0, 3693.0, 3696.5)
    bars[92] = _m15_bar(92, 3696.5, 3699.0, 3694.0, 3695.0)
    bars[93] = _m15_bar(93, 3695.0, 3697.0, 3692.5, 3693.5)
    bars[94] = _m15_bar(94, 3693.5, 3695.5, 3691.5, 3692.5)

    # idx=95: Kırmızı SSL Sweep mumu (O=3693.0, H=3695.20, L=3689.10 < 3690.00, C=3690.40)
    bars[95] = _m15_bar(95, 3693.0, 3695.20, 3689.10, 3690.40)
    # idx=96: Yeşil BULL CISD mumu (C=3696.80 > 3695.20)
    bars[96] = _m15_bar(96, 3690.45, 3697.50, 3690.20, 3696.80)
    # idx=97: BULL OB High (3695.20) fitil retest & reddi (L=3694.90 <= 3695.20, C=3697.20)
    bars[97] = _m15_bar(97, 3696.80, 3698.20, 3694.90, 3697.20)

    params = SweepCisdRetestParams().model_dump()
    req = BacktestRequest(symbol="XAUUSD", timeframe="15m", strategy_ids=[strat.id])
    cache = _CausalPrecomputeCache(bars)
    eval_fn, _ = _make_causal_signal_fn(strat, bars, req, params, cache)

    seen_dirs: set[Direction] = set()
    for i in range(len(bars)):
        fast = eval_fn(i)
        if i < 39:
            assert fast is None
            continue
        ref = strat.evaluate(
            StrategyContext(
                symbol="XAUUSD",
                timeframe="15m",
                bars=bars[: i + 1],
                live_price=bars[i].close,
                tp_r_multiple=req.tp_r_multiple,
                params=params,
            )
        )
        if ref.setup in (Direction.BUY, Direction.SELL):
            assert fast is not None, f"Bar {i}: evaluate() sinyal üretti ama O(N) backtest None döndü"
            assert fast[0] == ref.setup
            assert fast[1] == pytest.approx(ref.stop_loss, rel=1e-9, abs=1e-9)
            assert fast[2] == ref.zone_key
            if fast[4] is not None:
                assert fast[4] == pytest.approx(ref.take_profit_1, rel=1e-9, abs=1e-9)
            seen_dirs.add(fast[0])
        else:
            assert fast is None, f"Bar {i}: evaluate() {ref.stage_code} iken O(N) backtest sinyal üretti"

    assert seen_dirs == {Direction.BUY, Direction.SELL}
