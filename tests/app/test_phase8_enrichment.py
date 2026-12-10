"""Faz 8 testleri: Dinamik spread, ICT Killzone, PDH/PDL, DXY SMT Divergence ve Haber Kalkanı."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.backend.common.market_context import (
    compute_prev_day_hl,
    detect_session,
    detect_smt_divergence,
    estimate_spread_pips,
)
from app.backend.common.types import OHLCVBar
from app.backend.engine.news_calendar import EconomicCalendarService


def test_session_and_dynamic_spread():
    # Londra-NY Killzone (13:00 UTC) dar spread, Rollover (21:00 UTC) geniş spread
    s_ny = detect_session(datetime(2026, 6, 15, 13, 0, tzinfo=timezone.utc))
    assert s_ny["killzone"] is True and s_ny["code"] == "NY_KZ"

    s_off = detect_session(datetime(2026, 6, 15, 21, 30, tzinfo=timezone.utc))
    assert s_off["killzone"] is False

    sp_ny = estimate_spread_pips("XAUUSD", datetime(2026, 6, 15, 13, 0, tzinfo=timezone.utc))
    sp_asia = estimate_spread_pips("XAUUSD", datetime(2026, 6, 15, 2, 0, tzinfo=timezone.utc))
    sp_roll = estimate_spread_pips("XAUUSD", datetime(2026, 6, 15, 21, 0, tzinfo=timezone.utc))
    assert sp_ny < sp_asia < sp_roll


def test_prev_day_hl_and_smt_divergence():
    base = datetime(2026, 6, 14, 0, 0, tzinfo=timezone.utc)
    sym_bars = []
    dxy_bars = []
    for i in range(48):
        ts = base + timedelta(hours=i)
        # İkinci yarıda EURUSD daha düşük dip yaparken DXY daha yüksek tepe yapamıyor -> BULLISH_SMT
        if i < 24:
            e_low = 1.0900 if i != 18 else 1.0850
            d_high = 104.0 if i != 18 else 105.0
        else:
            e_low = 1.0910 if i != 38 else 1.0820  # yeni düşük dip!
            d_high = 104.0 if i != 38 else 104.6   # daha düşük tepe (DXY teyit etmedi!)
        sym_bars.append(
            OHLCVBar(
                symbol="EURUSD",
                timeframe="1h",
                timestamp=ts,
                open=1.0920,
                high=1.0980 if i >= 24 else 1.0960,
                low=e_low,
                close=1.0950,
                volume=100.0,
            )
        )
        dxy_bars.append(
            OHLCVBar(
                symbol="DXY",
                timeframe="1h",
                timestamp=ts,
                open=103.5,
                high=d_high,
                low=103.0,
                close=103.8,
                volume=100.0,
            )
        )

    pdhl = compute_prev_day_hl(sym_bars)
    assert pdhl is not None
    assert pdhl["pdh_broken"] is True
    assert pdhl["pdl_broken"] is True

    smt = detect_smt_divergence("EURUSD", sym_bars, dxy_bars, lookback=36)
    assert smt is not None
    assert smt["signal"] == "BULLISH_SMT"


def test_economic_calendar_fast_blackout(tmp_path):
    svc = EconomicCalendarService(parquet_path=tmp_path / "cal.parquet")
    svc._save_parquet(
        [
            {
                "id": "nfp-1",
                "title": "Non-Farm Payrolls",
                "country": "US",
                "currency": "USD",
                "date": "2025-05-02T12:30:00+00:00",
            }
        ]
    )
    # 20 dk önce -> bloklu
    blk = svc.blocks_symbol("XAUUSD", datetime(2025, 5, 2, 12, 10, tzinfo=timezone.utc))
    assert blk is not None and blk[0] == "NEWS_BLACKOUT"

    # 3 saat sonra -> serbest
    assert svc.blocks_symbol("XAUUSD", datetime(2025, 5, 2, 15, 30, tzinfo=timezone.utc)) is None

    # TRY hissesi USD haberinden etkilenmez
    assert svc.blocks_symbol("THYAO.IS", datetime(2025, 5, 2, 12, 10, tzinfo=timezone.utc)) is None


def test_rsi2_ma200_dip_strategy_and_sma5_exit():
    from app.backend.common.types import BacktestRequest, Direction
    from app.backend.engine.backtest import _CausalPrecomputeCache, _simulate_single_strategy
    from app.backend.strategies.base import StrategyContext
    from app.backend.strategies.rsi2_ma200 import Rsi2Ma200DipStrategy

    # 220 mum: güçlü yükseliş trendi (200MA üstü), ardından 3 mum sert dip -> RSI(2) < 10 -> sonra sıçrama
    base = datetime(2026, 1, 5, 10, 0, tzinfo=timezone.utc)
    bars: list[OHLCVBar] = []
    for i in range(230):
        ts = base + timedelta(hours=i)
        if i < 210:
            p = 2000.0 + i * 2.0
        elif i == 210:
            p = 2405.0  # dip 1
        elif i == 211:
            p = 2380.0  # dip 2
        elif i == 212:
            p = 2350.0  # sert dip 3 -> RSI(2) çok düşük ama 200MA (~2210) üstünde!
        else:
            p = 2365.0 + (i - 213) * 18.0  # 5MA üzerine hızlı sıçrama!
        bars.append(
            OHLCVBar(
                symbol="XAUUSD",
                timeframe="1h",
                timestamp=ts,
                open=p - 2.0,
                high=p + 6.0,
                low=p - 6.0,
                close=p,
                volume=100.0,
            )
        )

    strat = Rsi2Ma200DipStrategy()
    # Dip anında (i=212 -> bars[:213]) BUY kurulumu vermeli
    dec = strat.evaluate(StrategyContext("XAUUSD", "1h", bars[:213], live_price=bars[212].close))
    assert dec.setup == Direction.BUY
    assert dec.score >= 85
    assert dec.stop_loss is not None and dec.stop_loss < bars[212].close

    # Backtestte SMA5_EXIT ile kârlı çıkış yapmalı
    req = BacktestRequest(
        symbol="XAUUSD",
        timeframe="1h",
        strategy_ids=["rsi2_ma200_dip"],
        source="archive",
        use_calendar_shield=False,
        use_news_shield=False,
        initial_balance=50000.0,
    )
    # 5MA çıkışı açıkken SMA5_EXIT ile kârlı çıkış yapmalı
    p_sma5 = strat.parse_params({"use_sma5_exit": True, "max_hold_bars": 20}).model_dump()
    res = _simulate_single_strategy(bars, strat, req, p_sma5, _CausalPrecomputeCache(bars))
    assert len(res["trades"]) >= 1
    assert any(t["exit_reason"] == "SMA5_EXIT" for t in res["trades"])

    # Varsayılan (saf 1R/2R, max_hold_bars=0) TIME_EXIT ve SMA5_EXIT üretmemeli
    p_default = strat.params_model().model_dump()
    assert p_default["use_sma5_exit"] is False
    assert p_default["max_hold_bars"] == 0
    res0 = _simulate_single_strategy(bars, strat, req, p_default, _CausalPrecomputeCache(bars))
    assert all(t["exit_reason"] not in ("TIME_EXIT", "SMA5_EXIT") for t in res0["trades"])

