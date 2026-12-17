"""Performans darboğazı optimizasyonları için birim testleri."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from app.backend.common.types import OHLCVBar
from app.backend.engine.chart_overlays import load_htf_bars_for_strategies
from app.backend.providers.historical_archive import (
    HistoricalArchiveStore,
    _file_time_bounds_utc,
    write_histdata_parquet,
)
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.recep_htf_msb import RecepHtfMsbStrategy


def _make_m1_df(start_dt: datetime, minutes: int) -> pd.DataFrame:
    rows = []
    px = 2500.0
    for i in range(minutes):
        ts = start_dt + timedelta(minutes=i)
        rows.append(
            {
                "timestamp": ts,
                "open": px,
                "high": px + 1.0,
                "low": px - 1.0,
                "close": px + 0.25,
                "volume": 10.0,
            }
        )
        px += 0.05
    return pd.DataFrame(rows)


def _make_bars(symbol: str, tf: str, count: int) -> list[OHLCVBar]:
    base = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    step = 900 if tf == "15m" else 3600
    bars = []
    for i in range(count):
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timeframe=tf,
                timestamp=base + timedelta(seconds=step * i),
                open=2500.0 + i,
                high=2501.0 + i,
                low=2499.0 + i,
                close=2500.5 + i,
                volume=100.0,
                is_open=(i == count - 1),
            )
        )
    return bars


def test_file_time_bounds_utc():
    b_month = _file_time_bounds_utc("m1_2026_11.parquet")
    assert b_month == (
        datetime(2026, 11, 1, tzinfo=timezone.utc),
        datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    b_dec = _file_time_bounds_utc("m1_2026_12.parquet")
    assert b_dec == (
        datetime(2026, 12, 1, tzinfo=timezone.utc),
        datetime(2027, 1, 1, tzinfo=timezone.utc),
    )
    b_year = _file_time_bounds_utc("m1_2025.parquet")
    assert b_year == (
        datetime(2025, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert _file_time_bounds_utc("yahoo_1d.parquet") is None


@pytest.mark.asyncio
async def test_archive_status_and_tail_cache_invalidation(tmp_path: Path, monkeypatch):
    store = HistoricalArchiveStore(root_dir=tmp_path)
    sym_dir = tmp_path / "XAUUSD"
    sym_dir.mkdir(parents=True)

    # 300+ gün kapsama alanı için 2025 başı + 2026 Kasım dosyaları yaz
    write_histdata_parquet(_make_m1_df(datetime(2025, 1, 2, tzinfo=timezone.utc), 60), sym_dir / "m1_2025.parquet")
    write_histdata_parquet(_make_m1_df(datetime(2026, 11, 1, tzinfo=timezone.utc), 600), sym_dir / "m1_2026_11.parquet")

    read_calls = 0
    real_read_parquet = pd.read_parquet

    def counting_read_parquet(*args, **kwargs):
        nonlocal read_calls
        read_calls += 1
        return real_read_parquet(*args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", counting_read_parquet)

    st1 = store.get_status("XAUUSD")
    assert st1["ready"] is True
    assert read_calls == 2

    # İkinci çağrı dosya imzası değişmediği için disk okumadan önbellekten dönmeli
    st2 = store.get_status("XAUUSD")
    assert st2["ready"] is True
    assert read_calls == 2

    # load_recent_bars ilk çağrıda yalnızca 2026_11 dosyasını okumalı (2025'i atlamalı)
    read_calls = 0
    tail1 = await store.load_recent_bars("XAUUSD", timeframe="15m", count=20)
    assert len(tail1) == 20
    assert read_calls == 1

    # İkinci load_recent_bars çağrısı RAM LRU önbelleğinden 0 disk okumasıyla dönmeli
    tail2 = await store.load_recent_bars("XAUUSD", timeframe="15m", count=20)
    assert len(tail2) == 20
    assert read_calls == 1

    # Yeni aylık dosya eklendiğinde önbellek otomatik geçersizleşmeli
    read_calls = 0
    write_histdata_parquet(_make_m1_df(datetime(2026, 11, 20, tzinfo=timezone.utc), 120), sym_dir / "m1_2026_12.parquet")
    st3 = store.get_status("XAUUSD")
    assert st3["files_count"] == 3
    assert read_calls == 3


@pytest.mark.asyncio
async def test_router_get_bars_reuses_cache_across_smaller_limits():
    router = MarketDataRouter()
    fetch_count = 0

    async def fake_fetch_bars(symbol, timeframe="15m", limit=300, closed_only=False):
        nonlocal fetch_count
        fetch_count += 1
        return _make_bars(symbol, timeframe, min(limit, 400))

    router.biquote_rest.fetch_bars = fake_fetch_bars  # type: ignore[method-assign]

    bars500, src1 = await router.get_bars("XAUUSD", timeframe="15m", limit=500, closed_only=False, cache_ttl_seconds=10.0)
    assert src1 == "biquote"
    assert len(bars500) == 400
    assert fetch_count == 1

    # Aynı sembol/TF için daha küçük limit isteği dış API'ye gitmeden cache'ten dönmeli
    bars300, src2 = await router.get_bars("XAUUSD", timeframe="15m", limit=300, closed_only=True, cache_ttl_seconds=10.0)
    assert src2 == "cache"
    assert len(bars300) == 299  # closed_only son açık barı düşer
    assert fetch_count == 1


@pytest.mark.asyncio
async def test_recep_htf_loader_skips_non_5m_timeframes():
    router = MarketDataRouter()
    fetched_tfs: list[str] = []

    async def spy_get_bars(symbol, timeframe="15m", limit=300, closed_only=False, **kwargs):
        fetched_tfs.append(timeframe)
        return _make_bars(symbol, timeframe, 650), "biquote"

    router.get_bars = spy_get_bars  # type: ignore[method-assign]
    strat = RecepHtfMsbStrategy()

    # 15m / 1h / 1d grafikte Recep HTF yüklememeli
    htf_15m = await load_htf_bars_for_strategies(
        router,
        symbol="XAUUSD",
        strategies_with_params=[(strat, {})],
        ltf_timeframe="15m",
        is_live=True,
    )
    assert htf_15m == {}
    assert fetched_tfs == []

    # 5m yürütme zaman diliminde 15m + 1h yüklemeli
    htf_5m = await load_htf_bars_for_strategies(
        router,
        symbol="XAUUSD",
        strategies_with_params=[(strat, {})],
        ltf_timeframe="5m",
        is_live=True,
    )
    assert set(htf_5m.keys()) == {"15m", "1h"}
    assert set(fetched_tfs) == {"15m", "1h"}
