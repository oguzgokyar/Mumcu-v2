"""Faz 10 testleri: Çoklu Zaman Dilimli (Strateji Varsayılanı) Backtest, 1D NY-Close düzeltmesi,
200MA ısınma tamponu ve Çoklu Tarayıcı OTO-TF desteği."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from app.backend.common.types import BacktestRequest, OHLCVBar
from app.backend.engine.backtest import (
    BacktestEngine,
    _CausalPrecomputeCache,
    _simulate_single_strategy,
)
from app.backend.engine.scanner import MultiAssetScanner
from app.backend.providers.historical_archive import HistoricalArchiveStore
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.registry import StrategyRegistry
from app.backend.strategies.rsi2_ma200 import Rsi2Ma200DipStrategy


def test_1d_ny_close_summer_not_blocked_by_rollover_or_killzone():
    """Yaz saati (EDT) 1D NY-Close mumları 21:00 UTC damgalıdır;
    takvim (rollover/CME) ve killzone filtresi günlük sinyalleri bloklamamalı ve
    dinamik spread rollover cezası uygulamamalıdır."""
    # 240 günlük sentetik veri (hepsi 21:00 UTC — yaz saati NY Close!)
    base = datetime(2025, 3, 10, 21, 0, tzinfo=timezone.utc)
    bars: list[OHLCVBar] = []
    for i in range(240):
        # Hafta içi günler üret
        ts = base + timedelta(days=i)
        if i < 215:
            p = 2500.0 + i * 3.0
        elif i == 215:
            p = 3130.0
        elif i == 216:
            p = 3090.0
        elif i == 217:
            p = 3050.0  # Sert dip -> RSI(2) < 10, fiyat 200MA üstünde!
        else:
            p = 3070.0 + (i - 217) * 25.0
        bars.append(
            OHLCVBar(
                symbol="XAUUSD",
                timeframe="1d",
                timestamp=ts,
                open=p - 3.0,
                high=p + 12.0,
                low=p - 12.0,
                close=p,
                volume=500.0,
            )
        )

    strat = Rsi2Ma200DipStrategy()
    params = strat.params_model().model_dump()
    req = BacktestRequest(
        symbol="XAUUSD",
        timeframe="1d",
        strategy_ids=["rsi2_ma200_dip"],
        source="archive",
        use_calendar_shield=True,
        use_news_shield=True,
        use_dynamic_spread=True,
        killzone_only=True,
        initial_balance=50000.0,
    )

    res = _simulate_single_strategy(
        bars,
        strat,
        req,
        params,
        _CausalPrecomputeCache(bars),
        timeframe="1d",
    )
    assert res["timeframe"] == "1d"
    assert res["shield_stats"]["blocked_by_calendar"] == 0
    assert res["shield_stats"]["blocked_by_session"] == 0
    assert len(res["trades"]) >= 1
    # Rollover spread XAUUSD'de ~7.5 pip civarıdır; likit Londra/NY spread ~2.2 pip olmalı
    assert res["shield_stats"]["avg_spread_pips"] < 4.0


@pytest.mark.asyncio
async def test_multi_tf_strategy_default_backtest_with_warmup(tmp_path, temp_db):
    """strategy_default modunda her strateji kendi varsayılan TF'sinde koşmalı,
    kısa dönemde (3 ay) bile 1D 200MA ısınma tamponuyla çalışmalı ve timeframe_charts ayrı dönmeli."""
    store = HistoricalArchiveStore(root_dir=tmp_path)
    # 16 aylık sentetik M1 yerine 15m/1h/1d resample edilebilir 420 günlük saatlik-yoğun veri yaz
    # (M1 Parquet şeması: timestamp, open, high, low, close, volume — her iş günü 10:00, 12:00, 14:00, 16:00 UTC)
    rows = []
    start = datetime(2024, 9, 1, 0, 0, tzinfo=timezone.utc)
    price = 2400.0
    for day in range(440):
        dt_day = start + timedelta(days=day)
        if dt_day.weekday() >= 5:
            continue
        # Genel yükseliş trendi + son 3 ayda birkaç keskin 3 günlük dip
        if 360 <= day <= 362:
            price -= 28.0
        elif 390 <= day <= 392:
            price -= 30.0
        else:
            price += 2.2
        for hour in (8, 9, 10, 11, 12, 13, 14, 15):
            for minute in (0, 15, 30, 45):
                ts = dt_day.replace(hour=hour, minute=minute)
                jitter = ((hour * 4 + minute // 15) % 5 - 2) * 0.8
                c = price + jitter
                rows.append((ts, c - 0.5, c + 2.5, c - 2.5, c, 25.0))

    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    sym_dir = tmp_path / "XAUUSD"
    sym_dir.mkdir(parents=True, exist_ok=True)
    for yr, grp in df.groupby(df["timestamp"].dt.year):
        grp.to_parquet(sym_dir / f"m1_{yr}.parquet", index=False)

    router = MarketDataRouter(archive=store)
    engine = BacktestEngine(router=router, registry=StrategyRegistry(), db=temp_db)

    # 3 aylık test penceresinde 15m (bos_fvg_retest), 1h (sweep_choch_reversal), 1d (rsi2_ma200_dip) beraber koşuyor
    req = BacktestRequest(
        symbol="XAUUSD",
        timeframe="auto",
        timeframe_mode="strategy_default",
        strategy_ids=["bos_fvg_retest", "sweep_choch_reversal", "rsi2_ma200_dip"],
        source="archive",
        start_date="2025-08-01",
        end_date="2025-11-10",
        initial_balance=50000.0,
    )
    res = await engine.run(req)

    assert res["timeframe_mode"] == "strategy_default"
    assert res["timeframe"] == "auto"
    assert set(res["timeframes_used"]) == {"15m", "1h", "1d"}
    assert set(res["timeframe_charts"].keys()) == {"15m", "1h", "1d"}

    by_id = {r["strategy_id"]: r for r in res["results"]}
    assert by_id["bos_fvg_retest"]["timeframe"] == "15m"
    assert by_id["sweep_choch_reversal"]["timeframe"] == "1h"
    assert by_id["rsi2_ma200_dip"]["timeframe"] == "1d"

    # 3 aylık pencerede 1D için ısınma tamponu (warmup_bars > 150) yüklenmiş olmalı ve RSI2 işlemi üretilebilmeli
    assert by_id["rsi2_ma200_dip"]["warmup_bars"] >= 150
    assert by_id["rsi2_ma200_dip"]["warning"] is None
    # Hiçbir işlem test penceresi başlangıcından (2025-08-01) önce açılmamalı!
    cutoff_ts = int(datetime(2025, 8, 1, tzinfo=timezone.utc).timestamp())
    for r in res["results"]:
        for t in r["trades"]:
            assert t["entry_time"] >= cutoff_ts


@pytest.mark.asyncio
async def test_multi_tf_scanner_returns_per_strategy_timeframes():
    """scan_matrix_multi_tf her strateji hücresinde ve başlığında kendi zaman dilimini döndürmeli."""
    router = MarketDataRouter()
    reg = StrategyRegistry()
    scanner = MultiAssetScanner(router=router, registry=reg)

    async def _fake_scan_matrix(symbols, strategy_ids=None, timeframe="15m", strategy_params=None, tp_r_multiple=2.0):
        cols = [
            {"id": sid, "name": reg.get(sid).name, "category": reg.get(sid).category, "timeframe": timeframe}
            for sid in (strategy_ids or [])
            if reg.get(sid) is not None
        ]
        rows = [
            {
                "symbol": sym,
                "name": sym,
                "asset_class": "forex",
                "provider": "biquote",
                "digits": 2,
                "price": 2500.0,
                "bid": 2499.9,
                "ask": 2500.1,
                "spread_pips": 2.0,
                "price_source": "biquote",
                "change_pct": 0.1,
                "bars_count": 200,
                "best_score": 50,
                "has_signal": False,
                "cells": {
                    sid: {
                        "strategy_id": sid,
                        "strategy_name": reg.get(sid).name,
                        "timeframe": timeframe,
                        "setup": "NONE",
                        "score": 50,
                        "stage_code": "WAIT_ZONE",
                        "reason": f"tf={timeframe}",
                    }
                    for sid in (strategy_ids or [])
                },
            }
            for sym in symbols
        ]
        return {"updated_at": "2026-01-01T00:00:00Z", "timeframe": timeframe, "strategies": cols, "rows": rows, "signals_count": 0}, []

    scanner.scan_matrix = _fake_scan_matrix  # type: ignore[method-assign]
    snap, _ = await scanner.scan_matrix_multi_tf(
        symbols=["XAUUSD"],
        strategy_timeframes={
            "bos_fvg_retest": "15m",
            "sweep_choch_reversal": "1h",
            "rsi2_ma200_dip": "1d",
        },
    )
    assert snap["timeframe"] == "auto"
    assert [c["id"] for c in snap["strategies"]] == [
        "bos_fvg_retest",
        "sweep_choch_reversal",
        "rsi2_ma200_dip",
    ]
    assert [c["timeframe"] for c in snap["strategies"]] == ["15m", "1h", "1d"]
    cells = snap["rows"][0]["cells"]
    assert cells["bos_fvg_retest"]["timeframe"] == "15m"
    assert cells["sweep_choch_reversal"]["timeframe"] == "1h"
    assert cells["rsi2_ma200_dip"]["timeframe"] == "1d"
