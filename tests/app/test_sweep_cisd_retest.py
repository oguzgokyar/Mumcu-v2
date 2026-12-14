"""Sweep + CISD Retest strateji modülü birim, overlay, teslimat/tükenme, sıfır look-ahead ve backtest doğruluk testleri."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from app.backend.common.types import BacktestRequest, Direction, OHLCVBar
from app.backend.engine.backtest import (
    _CausalPrecomputeCache,
    _make_causal_signal_fn,
    _simulate_single_strategy,
)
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
    base = start or datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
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
    14 Aralık 2026 XAUUSD 15m grafik kurulumunu birebir temsil eden deterministik seri (61 bar):
    - idx=22: Dış ana Swing Low (External SSL @ 3683.62)
    - idx 25..47: Üst bant (3718-3732) -> SMA(50) ~ 3716 civarında oluşur (düşüş eğilimi teyidi)
    - idx=48: İç sabah Swing Low (Internal SSL @ 3700.00 — sonrası BOS/Trail referansı)
    - idx=51: İç sabah Swing High (BSL @ 3715.30, confirmed_idx=53)
    - idx=56 (10:00): Yeşil manipülasyon/sweep mumu (O=3710.20, H=3715.95, L=3707.66, C=3715.10)
    - idx=57 (10:15): Sert kırmızı Bearish Engulfing / CISD mumu (O=3715.15, H=3715.30, L=3703.65, C=3705.80 < 3707.66)
    - idx=58 (10:30): OB alt sınırı (3707.66) fitil retest & reddi mumu (O=3705.80, H=3708.25, L=3701.90, C=3705.40)
    - idx=59 (10:45): Devam mumu (O=3705.40, H=3707.90, L=3701.30, C=3701.65)
    - idx=60 (11:00): İç 3700.00 desteğini kıran BOS mumu (O=3701.60, H=3705.02, L=3692.50, C=3694.85) -> Trail SL = 3705.02
    """
    bars: list[OHLCVBar] = []
    for i in range(56):
        mid = 3720.0 + 3.0 * math.sin(i * 0.35)
        bars.append(_m15_bar(i, mid - 1.5, mid + 3.5, mid - 3.5, mid + 1.5))

    # Dış ana Swing Low @ idx=22 (3683.62) — sonrasında kırılmamış kalmalı
    bars[20] = _m15_bar(20, 3698.0, 3700.0, 3690.0, 3691.0)
    bars[21] = _m15_bar(21, 3691.0, 3693.0, 3686.0, 3687.0)
    bars[22] = _m15_bar(22, 3687.0, 3692.0, 3683.62, 3690.5)
    bars[23] = _m15_bar(23, 3690.5, 3698.0, 3688.0, 3697.0)
    bars[24] = _m15_bar(24, 3697.0, 3706.0, 3695.0, 3705.0)

    # idx 25..45 arası yüksek bant (3718-3730): Asya zirvesi sonrası düşüş bağlamı (SMA50 ~ 3715)
    for i in range(25, 46):
        mid = 3723.0 + 2.5 * math.sin(i * 0.4)
        bars[i] = _m15_bar(i, mid - 1.2, mid + 3.2, mid - 3.2, mid + 1.2)

    # İç Swing Low @ idx=48 (3700.00)
    bars[46] = _m15_bar(46, 3708.0, 3709.5, 3703.0, 3704.0)
    bars[47] = _m15_bar(47, 3704.0, 3705.5, 3701.2, 3702.0)
    bars[48] = _m15_bar(48, 3702.0, 3711.5, 3700.00, 3710.8)
    bars[49] = _m15_bar(49, 3710.8, 3713.0, 3705.0, 3709.0)
    bars[50] = _m15_bar(50, 3709.0, 3713.5, 3706.0, 3711.0)

    # İç Swing High (BSL) @ idx=51 (3715.30), confirmed_idx=53
    bars[51] = _m15_bar(51, 3711.0, 3715.30, 3708.5, 3710.5)
    bars[52] = _m15_bar(52, 3710.5, 3713.0, 3705.0, 3706.5)
    bars[53] = _m15_bar(53, 3706.5, 3710.8, 3704.8, 3708.5)
    bars[54] = _m15_bar(54, 3708.5, 3711.0, 3705.5, 3708.3)
    bars[55] = _m15_bar(55, 3708.3, 3713.2, 3707.3, 3710.2)

    # idx=56 (10:00): BSL Sweep (3715.95 > 3715.30, close=3715.10)
    bars.append(_m15_bar(56, 3710.20, 3715.95, 3707.66, 3715.10))
    # idx=57 (10:15): CISD Bearish Engulfing (close=3705.80 < 3707.66)
    bars.append(_m15_bar(57, 3715.15, 3715.30, 3703.65, 3705.80))
    # idx=58 (10:30): OB Low (3707.66) Retest & Rejection (high=3708.25 >= 3707.66, close=3705.40)
    bars.append(_m15_bar(58, 3705.80, 3708.25, 3701.90, 3705.40))
    # idx=59 (10:45): İkinci temas (artık ilk retest tüketildiği için yeni sinyal üretmemeli)
    bars.append(_m15_bar(59, 3705.40, 3707.90, 3701.30, 3701.65))
    # idx=60 (11:00): İç 3700.00 desteğini kıran BOS impuls mumu (high=3705.02 -> Trail SL)
    bars.append(_m15_bar(60, 3701.60, 3705.02, 3692.50, 3694.85))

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
    assert meta["defaults"]["trend_sma_period"] == 50


def test_bear_sweep_cisd_retest_anatomy_and_three_rays_overlays():
    strat = SweepCisdRetestStrategy()
    series = _build_chart_like_bear_cisd_series()

    # 1. CISD kapanış mumunda (idx=57, 10:15): retest modunda WAIT_ZONE (55 puan) + beklenen DOL kontrol listesi
    bars_cisd = series[:58]
    dec_wait = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_cisd, live_price=bars_cisd[-1].close)
    )
    assert dec_wait.setup == Direction.NONE
    assert dec_wait.stage_code == "WAIT_ZONE"
    assert dec_wait.score == 55
    assert dec_wait.zone_bottom == pytest.approx(3707.66)
    assert dec_wait.zone_top == pytest.approx(3715.95)
    assert any("Beklenen Dış Likidite Hedefi" in c["step"] for c in dec_wait.checklist)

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

    # 2. Retest mumunda (idx=58, 10:30): hem OB içi canlı fiyatta (3707.66) hem kapanışta SELL READY!
    bars_retest = series[:59]
    dec_live_touch = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_retest, live_price=3707.66)
    )
    assert dec_live_touch.setup == Direction.SELL
    assert dec_live_touch.stage_code == "READY"
    assert dec_live_touch.score == 90
    assert dec_live_touch.stop_loss is not None and dec_live_touch.stop_loss > 3715.95
    assert dec_live_touch.take_profit_1 is not None
    assert 3682.5 < dec_live_touch.take_profit_1 < 3683.62

    dec_bar_close = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_retest, live_price=bars_retest[-1].close)
    )
    assert dec_bar_close.setup == Direction.SELL
    assert dec_bar_close.stage_code == "READY"

    # 3. Bir sonraki mumda (idx=59, 10:45): ilk retest tüketildiği için tekrar sinyal üretmemeli
    bars_after = series[:60]
    dec_used = strat.evaluate(
        StrategyContext("XAUUSD", "15m", bars_after, live_price=bars_after[-1].close)
    )
    assert dec_used.setup == Direction.NONE
    assert dec_used.stage_code == "WAIT_ZONE"

    # 4. BOS mumu sonrası (idx=60, 11:00): Overlay'de 3 mor ışın + CISD eşiği tam genişlikte görünmeli
    ctx_bos = StrategyContext("XAUUSD", "15m", series, live_price=series[-1].close)
    dec_bos = strat.evaluate(ctx_bos)
    ov = strat.build_overlays(ctx_bos, dec_bos)
    last_t = int(series[-1].timestamp.timestamp())

    assert ov["fvgs"] == []
    assert ov["suppress_setup_zone_box"] is True
    assert [m["key"] for m in ov["layers_meta"]] == [
        "ob",
        "bos",
        "liquidity",
        "markers",
        "indicators",
        "swings",
    ]
    assert any(o["label"] == "CISD OB-" for o in ov["obs"])
    # CISD- çizgisi last_t'ye kadar uzanmalı (1 mumluk kısa çizgi kalmamalı!)
    cisd_line = next(b for b in ov["bos_choch"] if b["label"] == "CISD-")
    assert cisd_line["price"] == pytest.approx(3707.66)
    assert cisd_line["end_time"] == last_t
    # 1. Mor Işın: Sweep Tepe (SL Ref) @ 3715.95
    assert any(
        l["label"] == "Sweep Tepe (SL Ref)" and l["price"] == pytest.approx(3715.95)
        for l in ov["liquidity"]
    )
    # 2. Mor Işın: Trail SL (BOS) @ 3705.02 (primary, tam görünür)
    assert any(
        b["label"] == "Trail SL (BOS)"
        and b["price"] == pytest.approx(3705.02)
        and b["role"] == "primary"
        for b in ov["bos_choch"]
    )
    # 3. Mor Işın: Hedef SSL @ 3683.62
    assert any("Hedef SSL" in l["label"] for l in ov["liquidity"])


def test_pre_retest_exhaustion_rejects_v_reversal():
    """CISD mumu veya ara mum zaten >2.4 ATR çakılıp hedefi tükettiyse sonraki V-dönüşüne işlem açmamalı."""
    strat = SweepCisdRetestStrategy()
    series = _build_chart_like_bear_cisd_series()
    # idx=57 (CISD mumu) daha retest olmadan 3678'e kadar (30$ > 2.4*ATR) çakılmış olsun
    exhausted = list(series[:57]) + [
        _m15_bar(57, 3715.15, 3715.30, 3678.00, 3682.00),
        _m15_bar(58, 3682.00, 3708.20, 3681.50, 3707.70),  # V-şeklinde OB'ye sert geri dönüş
    ]
    dec = strat.evaluate(
        StrategyContext("XAUUSD", "15m", exhausted, live_price=exhausted[-1].close)
    )
    assert dec.setup == Direction.NONE
    assert dec.stage_code == "NO_ZONE"


def test_backtest_conservative_trail_sl_priority_over_tp_on_same_bar():
    """Aynı mum içinde hem aktif Trail SL hem TP görülürse muhafazakâr kural gereği TRAIL_SL çalışmalıdır."""
    strat = SweepCisdRetestStrategy()
    series = list(_build_chart_like_bear_cisd_series())
    # idx=58 (10:30) sinyal üretir -> idx=59 (10:45) açılışında SELL girer -> idx=60 (11:00) BOS kırıp Trail SL=3705.02+buf kurar.
    # idx=61 mumunda hem yukarıda Trail SL (3709.0 > 3705.5) hem aşağıda TP (3680.0 < 3683.0) aynı mumda görülsün:
    series.append(_m15_bar(61, 3695.0, 3709.0, 3680.0, 3685.0))

    req = BacktestRequest(
        symbol="XAUUSD",
        timeframe="15m",
        strategy_ids=[strat.id],
        use_calendar_shield=False,
        use_news_shield=False,
    )
    res = _simulate_single_strategy(
        series,
        strat,
        req,
        strat.params_model().model_dump(),
        _CausalPrecomputeCache(series),
    )
    sell_trades = [t for t in res["trades"] if t["direction"] == "SELL"]
    assert len(sell_trades) == 1
    assert sell_trades[0]["exit_reason"] == "TRAIL_SL"
    # Başlangıç stop_loss (1R hesabı için) ezilmemiş olmalı (> 3715.95)
    assert sell_trades[0]["stop_loss"] > 3715.95


def test_zero_lookahead_and_o_n_backtest_exact_parity():
    """O(N) backtest sinyal fonksiyonu, her bar i için evaluate(bars[:i+1]) ile 0 sapma üretmelidir."""
    strat = SweepCisdRetestStrategy()
    bear_series = _build_chart_like_bear_cisd_series()

    # Devamına yükseliş trendine geçen simetrik bir BULL Sweep + CISD + Retest kurulumu ekle (61..125)
    bars = list(bear_series)
    for i in range(61, 125):
        # Kademeli yükselen bant -> SMA(50) ~ 3703 olurken fiyat 3710+ bandında BULL uyumlu olur
        mid = 3696.0 + (i - 61) * 0.35 + 2.2 * math.sin(i * 0.35)
        bars.append(_m15_bar(i, mid - 1.2, mid + 3.0, mid - 3.0, mid + 1.2))

    # Dış ana Swing High (External BSL @ 3748.00) @ idx=80
    bars[78] = _m15_bar(78, 3732.0, 3736.0, 3730.0, 3735.0)
    bars[79] = _m15_bar(79, 3735.0, 3742.0, 3734.0, 3741.0)
    bars[80] = _m15_bar(80, 3741.0, 3748.00, 3738.0, 3739.0)
    bars[81] = _m15_bar(81, 3739.0, 3741.0, 3732.0, 3733.0)
    bars[82] = _m15_bar(82, 3733.0, 3735.0, 3726.0, 3727.0)

    # İç Swing Low (SSL) @ idx=114 (3712.00), confirmed_idx=116
    bars[112] = _m15_bar(112, 3718.0, 3720.0, 3715.0, 3716.0)
    bars[113] = _m15_bar(113, 3716.0, 3717.5, 3713.5, 3714.0)
    bars[114] = _m15_bar(114, 3714.0, 3717.0, 3712.00, 3716.5)
    bars[115] = _m15_bar(115, 3716.5, 3720.0, 3715.0, 3718.5)
    bars[116] = _m15_bar(116, 3718.5, 3721.0, 3716.0, 3717.0)
    bars[117] = _m15_bar(117, 3717.0, 3719.0, 3714.5, 3715.5)
    bars[118] = _m15_bar(118, 3715.5, 3717.5, 3713.5, 3714.5)

    # idx=119: Kırmızı SSL Sweep teslimat mumu (O=3715.0, H=3717.20, L=3711.10 < 3712.00, C=3712.40)
    bars[119] = _m15_bar(119, 3715.0, 3717.20, 3711.10, 3712.40)
    # idx=120: Yeşil BULL CISD mumu (C=3718.80 > 3717.20 ve C > SMA50)
    bars[120] = _m15_bar(120, 3712.45, 3719.50, 3712.20, 3718.80)
    # idx=121: BULL OB High (3717.20) fitil retest & reddi (L=3716.90 <= 3717.20, C=3719.20)
    bars[121] = _m15_bar(121, 3718.80, 3720.20, 3716.90, 3719.20)

    for sma_p in (50, 0):
        params = SweepCisdRetestParams(trend_sma_period=sma_p).model_dump()
        req = BacktestRequest(symbol="XAUUSD", timeframe="15m", strategy_ids=[strat.id])
        cache = _CausalPrecomputeCache(bars)
        eval_fn, _ = _make_causal_signal_fn(strat, bars, req, params, cache)

        seen_dirs: set[Direction] = set()
        for i in range(len(bars)):
            fast = eval_fn(i)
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
                assert fast is not None, f"SMA={sma_p} Bar {i}: evaluate() sinyal üretti ama O(N) backtest None döndü"
                assert fast[0] == ref.setup
                assert fast[1] == pytest.approx(ref.stop_loss, rel=1e-9, abs=1e-9)
                assert fast[2] == ref.zone_key
                if fast[4] is not None:
                    assert fast[4] == pytest.approx(ref.take_profit_1, rel=1e-9, abs=1e-9)
                seen_dirs.add(fast[0])
            else:
                assert fast is None, f"SMA={sma_p} Bar {i}: evaluate() {ref.stage_code} iken O(N) backtest sinyal üretti"

        assert seen_dirs == {Direction.BUY, Direction.SELL}
