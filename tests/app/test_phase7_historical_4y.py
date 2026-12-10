"""4 Yıllık Tarihsel Arşiv (HistData EST->UTC, Parquet Resample) ve Hızlı Causal Backtest Testleri."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.backend.common.types import BacktestRequest
from app.backend.engine.backtest import BacktestEngine
from app.backend.providers.historical_archive import HistoricalArchiveStore, parse_histdata_csv_bytes
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.registry import StrategyRegistry


def test_histdata_est_to_utc_and_cleaning():
    # HistData sabit EST (UTC-5): 20250101 180000 -> 2025-01-01 23:00:00 UTC
    sample = (
        b"20250101 180000;2625.10;2626.00;2624.50;2625.50;0\n"
        b"20250101 180000;2625.10;2626.20;2624.50;2625.80;0\n"  # duplicate timestamp
        b"20250101 180100;-1.0;2626.00;2624.00;2625.00;0\n"  # invalid negative price
        b"20250101 180200;2625.80;2627.00;2625.20;2626.50;0\n"
    )
    df, stats = parse_histdata_csv_bytes(sample)
    assert len(df) == 2
    assert stats["duplicates"] == 1
    assert stats["invalid"] == 1
    assert df["timestamp"].iloc[0] == datetime(2025, 1, 1, 23, 0, tzinfo=timezone.utc)
    assert df["close"].iloc[0] == 2625.80  # keep last duplicate


@pytest.mark.asyncio
async def test_historical_archive_parquet_resample_and_backtest(tmp_path, temp_db):
    store = HistoricalArchiveStore(root_dir=tmp_path)
    # 120 saatlik sentetik M1 verisi (7200 dakika) -> 1h resample -> 120 mum
    lines = []
    base_price = 2500.0
    start = datetime(2025, 1, 2, 0, 0)
    for m in range(7200):
        dt = start + __import__("datetime").timedelta(minutes=m)
        p = base_price + ((m % 180) - 90) * 0.12 + (m / 300.0)
        lines.append(f"{dt.strftime('%Y%m%d %H%M%S')};{p:.2f};{p+1.2:.2f};{p-1.1:.2f};{p+0.3:.2f};10")
    df, _ = parse_histdata_csv_bytes("\n".join(lines).encode("utf-8"))

    sym_dir = tmp_path / "XAUUSD"
    sym_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(sym_dir / "m1_2025.parquet", index=False)

    bars, meta = await store.load_bars(
        "XAUUSD",
        timeframe="1h",
        start_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
        end_date=datetime(2025, 1, 10, tzinfo=timezone.utc),
        auto_sync=False,
        stitch_live=False,
    )
    assert len(bars) == 120
    assert meta["source"] == "histdata_4y"

    # Hızlı O(N) causal backtest 3 stratejiyle çalışıp muhasebeyi tutturmalı
    router = MarketDataRouter(archive=store)
    engine = BacktestEngine(router=router, registry=StrategyRegistry(), db=temp_db)
    req = BacktestRequest(
        symbol="XAUUSD",
        timeframe="1h",
        strategy_ids=["bos_fvg_retest", "ob_liquidity_sweep", "sweep_choch_reversal"],
        source="archive",
        start_date="2025-01-01",
        end_date="2025-01-10",
        initial_balance=50000.0,
    )
    res = await engine.run(req)
    assert res["bars_count"] == 120
    assert len(res["results"]) == 3
    for r in res["results"]:
        sum_pnl = round(sum(t["pnl"] for t in r["trades"]), 2)
        diff = round(r["metrics"]["final_balance"] - r["metrics"]["initial_balance"], 2)
        assert abs(sum_pnl - diff) <= 0.05


@pytest.mark.asyncio
async def test_backtest_zero_lookahead_future_mutation():
    """Gelecekteki mumlar değiştirildiğinde geçmişte açılan işlemler birebir aynı kalmalı."""
    from app.backend.engine.backtest import _CausalPrecomputeCache, _simulate_single_strategy
    from app.backend.providers.csv_provider import CsvProvider

    bars = await CsvProvider().fetch_bars("EURUSD", timeframe="15m", limit=360)
    cutoff = 240
    cutoff_ts = int(bars[cutoff].timestamp.timestamp())

    # Gelecekteki mumları (cutoff+1 sonrası) ciddi şekilde boz
    mutated = list(bars)
    for k in range(cutoff + 1, len(mutated)):
        b = mutated[k]
        mutated[k] = b.model_copy(
            update={
                "open": b.open * 1.15,
                "high": b.high * 1.18,
                "low": b.low * 1.12,
                "close": b.close * 1.15,
            }
        )

    req = BacktestRequest(
        symbol="EURUSD",
        timeframe="15m",
        strategy_ids=["ob_liquidity_sweep", "sweep_choch_reversal"],
        source="csv",
        limit=360,
        initial_balance=50000.0,
    )
    reg = StrategyRegistry()
    cache_orig = _CausalPrecomputeCache(bars)
    cache_mut = _CausalPrecomputeCache(mutated)

    for sid in ["ob_liquidity_sweep", "sweep_choch_reversal"]:
        strat = reg.get(sid)
        assert strat is not None
        params = strat.params_model().model_dump()
        r1 = _simulate_single_strategy(bars, strat, req, params, cache_orig)
        r2 = _simulate_single_strategy(mutated, strat, req, params, cache_mut)

        past_t1 = [
            (t["entry_time"], t["direction"], t["entry_price"], t["stop_loss"])
            for t in r1["trades"]
            if t["exit_time"] < cutoff_ts
        ]
        past_t2 = [
            (t["entry_time"], t["direction"], t["entry_price"], t["stop_loss"])
            for t in r2["trades"]
            if t["exit_time"] < cutoff_ts
        ]
        assert past_t1 == past_t2


def test_histdata_eu_dst_summer_vs_winter_and_idempotent_migration(tmp_path):
    """HistData kışın +5h, Avrupa yaz saatinde (EEST) +4h olarak UTC'ye çevrilmeli ve migrasyon idempotent olmalı."""
    import pandas as pd
    from app.backend.providers.historical_archive import (
        migrate_legacy_parquet_file,
        read_parquet_tz_version,
    )

    sample = (
        b"20260109 083000;1.16400;1.16500;1.16200;1.16390;0\n"  # Kış NFP -> 13:30 UTC
        b"20260318 130000;4889.00;4899.00;4887.00;4895.00;0\n"  # ABD yaz, Avrupa kış -> 18:00 UTC (+5h)
        b"20260617 140000;4379.00;4380.00;4336.00;4348.00;0\n"  # Avrupa yaz FOMC -> 18:00 UTC (+4h)
        b"20260702 083000;1.13988;1.14404;1.13986;1.14387;0\n"  # Avrupa yaz NFP -> 12:30 UTC (+4h)
        b"20261106 083000;1.11637;1.11649;1.11439;1.11490;0\n"  # Kış NFP -> 13:30 UTC (+5h)
    )
    df, _ = parse_histdata_csv_bytes(sample)
    ts_list = [t.to_pydatetime() for t in df["timestamp"]]
    assert ts_list == [
        datetime(2026, 1, 9, 13, 30, tzinfo=timezone.utc),
        datetime(2026, 3, 18, 18, 0, tzinfo=timezone.utc),
        datetime(2026, 6, 17, 18, 0, tzinfo=timezone.utc),
        datetime(2026, 7, 2, 12, 30, tzinfo=timezone.utc),
        datetime(2026, 11, 6, 13, 30, tzinfo=timezone.utc),
    ]

    # Eski (sabit +5h) legacy Parquet oluştur ve migrate et
    legacy_df = pd.DataFrame(
        {
            "timestamp": [
                pd.Timestamp("2026-01-09 13:30:00+00:00"),
                pd.Timestamp("2026-07-02 13:30:00+00:00"),  # eski yanlış (+5h)
                pd.Timestamp("2026-11-06 13:30:00+00:00"),
            ],
            "open": [1.1, 1.14, 1.11],
            "high": [1.11, 1.15, 1.12],
            "low": [1.09, 1.13, 1.10],
            "close": [1.105, 1.145, 1.115],
            "volume": [0.0, 0.0, 0.0],
        }
    )
    fp = tmp_path / "m1_2026_test.parquet"
    legacy_df.to_parquet(fp, index=False)
    assert read_parquet_tz_version(fp) is None

    assert migrate_legacy_parquet_file(fp) is True
    assert read_parquet_tz_version(fp) == "eu_dst_v2"
    fixed = pd.read_parquet(fp)
    assert [t.to_pydatetime() for t in fixed["timestamp"]] == [
        datetime(2026, 1, 9, 13, 30, tzinfo=timezone.utc),
        datetime(2026, 7, 2, 12, 30, tzinfo=timezone.utc),
        datetime(2026, 11, 6, 13, 30, tzinfo=timezone.utc),
    ]
    # İkinci kez çağrıldığında dokunmamalı (idempotent)
    assert migrate_legacy_parquet_file(fp) is False


@pytest.mark.asyncio
async def test_ny_close_vs_utc_4h_1d_alignment(tmp_path):
    """NY Close hizalaması Pazar cüce mumu üretmeden 22:00 UTC (kış) 1D/4H sınırlarını korumalı."""
    from datetime import timedelta
    import pandas as pd
    from app.backend.providers.historical_archive import write_histdata_parquet

    # Kış haftası: Pazar 2026-01-04 22:00 UTC -> Cuma 2026-01-09 21:59 UTC (tam 5 işlem günü)
    start = datetime(2026, 1, 4, 22, 0, tzinfo=timezone.utc)
    rows = []
    for h in range(120):
        ts = start + timedelta(hours=h)
        p = 1.1000 + h * 0.0001
        rows.append((ts, p, p + 0.0005, p - 0.0005, p + 0.0002, 10.0))
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    sym_dir = tmp_path / "EURUSD"
    sym_dir.mkdir(parents=True, exist_ok=True)
    write_histdata_parquet(df, sym_dir / "m1_2026.parquet")

    store = HistoricalArchiveStore(root_dir=tmp_path)
    bars_ny, meta_ny = await store.load_bars(
        "EURUSD",
        timeframe="1d",
        start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end_date=datetime(2026, 1, 12, tzinfo=timezone.utc),
        auto_sync=False,
        stitch_live=False,
        session_align="ny_close",
    )
    assert meta_ny["candle_align"] == "ny_close"
    assert len(bars_ny) == 5  # Pazar cüce mumu yok, tam 5 günlük mum!
    assert all(b.timestamp.hour == 22 for b in bars_ny)

    bars_ny_4h, _ = await store.load_bars(
        "EURUSD",
        timeframe="4h",
        start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end_date=datetime(2026, 1, 12, tzinfo=timezone.utc),
        auto_sync=False,
        stitch_live=False,
        session_align="ny_close",
    )
    assert [b.timestamp.hour for b in bars_ny_4h[:6]] == [22, 2, 6, 10, 14, 18]

    bars_utc, meta_utc = await store.load_bars(
        "EURUSD",
        timeframe="1d",
        start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        end_date=datetime(2026, 1, 12, tzinfo=timezone.utc),
        auto_sync=False,
        stitch_live=False,
        session_align="utc",
    )
    assert meta_utc["candle_align"] == "utc"
    assert len(bars_utc) == 6  # UTC modunda Pazar 22:00-23:59 ayrı cüce gün oluşturur


def test_yahoo_trailing_snapshot_merge_and_session_4h():
    """Yahoo son ara dakika snapshot'ı birleştirilmeli ve hisse 4H mumları borsa seansına hizalanmalı."""
    from app.backend.common.types import OHLCVBar
    from app.backend.providers.yahoo_provider import _merge_spurious_trailing_snapshot, _resample_4h_session

    bars = [
        OHLCVBar(symbol="THYAO.IS", timeframe="1h", timestamp=datetime(2026, 12, 10, 7, 0, tzinfo=timezone.utc), open=300, high=305, low=299, close=304, volume=100),
        OHLCVBar(symbol="THYAO.IS", timeframe="1h", timestamp=datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc), open=304, high=308, low=303, close=307, volume=120),
        OHLCVBar(symbol="THYAO.IS", timeframe="1h", timestamp=datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc), open=307, high=309, low=305, close=306, volume=90),
        OHLCVBar(symbol="THYAO.IS", timeframe="1h", timestamp=datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc), open=306, high=310, low=305, close=309, volume=110),
        OHLCVBar(symbol="THYAO.IS", timeframe="1h", timestamp=datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc), open=309, high=312, low=308, close=311, volume=80),
        # Yahoo canlı sahte ara snapshot barı (11:00'dan 19 dk sonra)
        OHLCVBar(symbol="THYAO.IS", timeframe="1h", timestamp=datetime(2026, 12, 10, 11, 19, tzinfo=timezone.utc), open=311, high=314, low=310, close=313, volume=20),
    ]
    cleaned = _merge_spurious_trailing_snapshot(bars, "1h")
    assert len(cleaned) == 5
    assert cleaned[-1].timestamp == datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc)
    assert cleaned[-1].high == 314
    assert cleaned[-1].close == 313

    bars_4h = _resample_4h_session(cleaned, "THYAO.IS")
    assert [b.timestamp.hour for b in bars_4h] == [7, 11]  # BIST 10:00 ve 14:00 TR açılışları!
    assert bars_4h[0].high == 310
    assert bars_4h[1].high == 314


@pytest.mark.asyncio
async def test_tick_stream_coalescer_preserves_window_high_low():
    """250 ms penceresindeki ara spike iğneleri (window_high/low) korunmalı."""
    from app.backend.api.websocket_hub import TickStreamCoalescer, WebSocketHub
    from app.backend.common.types import Tick

    captured = []

    class DummyHub(WebSocketHub):
        async def broadcast(self, event, data):
            captured.append((event, data))

    coalescer = TickStreamCoalescer(hub=DummyHub())
    now = datetime.now(timezone.utc)
    for px in [3780.0, 3784.5, 3777.2, 3780.1]:
        coalescer.push(
            Tick(symbol="XAUUSD", bid=px - 0.1, ask=px + 0.1, mid=px, timestamp=now, epoch=now.timestamp())
        )
    sent = await coalescer.flush_once()
    assert sent == 1
    item = captured[0][1]["ticks"]["XAUUSD"]
    assert item["mid"] == 3780.1
    assert item["window_high"] == 3784.5
    assert item["window_low"] == 3777.2


