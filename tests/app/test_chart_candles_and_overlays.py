"""Grafik mum dikişi, Backtest uzun işlem penceresi ve overlay sayaç eşitliği regresyon testleri."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.backend.common.types import OHLCVBar
from app.backend.engine.chart_overlays import (
    build_strategy_chart_bundle,
    load_cockpit_window_bars,
    stitch_archive_prefix_safe,
)
from app.backend.main import create_app
from app.backend.strategies.registry import StrategyRegistry


def _mk_bars(
    start: datetime,
    count: int,
    step_sec: int,
    base_price: float,
    *,
    symbol: str = "XAUUSD",
    tf: str = "5m",
) -> list[OHLCVBar]:
    out: list[OHLCVBar] = []
    for i in range(count):
        p = base_price + (i % 5) * 0.5
        out.append(
            OHLCVBar(
                symbol=symbol,
                timeframe=tf,
                timestamp=start + timedelta(seconds=i * step_sec),
                open=p,
                high=p + 1.2,
                low=p - 1.2,
                close=p + 0.3,
                volume=100.0,
            )
        )
    return out


def test_stitch_archive_prefix_safe_rejects_month_gap_and_allows_weekend():
    # 1. 1 aylık boşluk (Kasım -> Aralık, 250$ uçurum): dikiş YAPILMAMALI!
    arch_nov = _mk_bars(datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc), 100, 300, 3895.0, tf="5m")
    live_dec = _mk_bars(datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc), 180, 300, 3695.0, tf="5m")
    merged, stitched = stitch_archive_prefix_safe(live_dec, arch_nov, timeframe="5m", target_limit=300)
    assert stitched is False
    assert len(merged) == len(live_dec)
    assert merged[0].timestamp == live_dec[0].timestamp

    # 2. Normal 52 saatlik hafta sonu boşluğu: güvenle dikilmeli!
    arch_fri = _mk_bars(datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc), 120, 300, 3700.0, tf="5m")
    live_mon = _mk_bars(datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc), 180, 300, 3702.0, tf="5m")
    merged2, stitched2 = stitch_archive_prefix_safe(live_mon, arch_fri, timeframe="5m", target_limit=260)
    assert stitched2 is True
    assert len(merged2) == 260
    assert merged2[0].timestamp < live_mon[0].timestamp
    assert merged2[-1].timestamp == live_mon[-1].timestamp


def test_build_strategy_chart_bundle_syncs_layers_meta_counts_after_trim():
    bars = _mk_bars(datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc), 260, 900, 2000.0, tf="15m")
    # Dalgalı yapı ekle ki swing/BOS/FVG üretilsin
    for idx, b in enumerate(bars):
        wave = ((idx % 18) - 9) * 1.4
        bars[idx] = OHLCVBar(
            symbol=b.symbol,
            timeframe=b.timeframe,
            timestamp=b.timestamp,
            open=2000.0 + wave,
            high=2000.0 + wave + 2.0,
            low=2000.0 + wave - 2.0,
            close=2000.0 + wave + (0.8 if idx % 2 == 0 else -0.8),
            volume=100.0,
        )

    reg = StrategyRegistry()
    strat = reg.get("bos_fvg_retest")
    assert strat is not None
    vis_start = int(bars[180].timestamp.timestamp())
    _, ov = build_strategy_chart_bundle(
        strat,
        symbol="XAUUSD",
        timeframe="15m",
        bars=bars,
        visible_start_time=vis_start,
    )
    field_map = {
        "fvg": "fvgs",
        "ob": "obs",
        "bos": "bos_choch",
        "liquidity": "liquidity",
        "swings": "swings",
        "indicators": "indicator_lines",
        "markers": "markers",
    }
    for m in ov["layers_meta"]:
        actual_len = len(ov.get(field_map[m["key"]]) or [])
        assert m["count"] == actual_len, f"{m['key']} meta={m['count']} != actual={actual_len}"


@pytest.mark.asyncio
async def test_load_cockpit_window_bars_keeps_recent_1d_signal_and_skips_stale_archive():
    arch_nov = _mk_bars(datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc), 30, 86400, 200.0, symbol="AAPL", tf="1d")
    live_dec = _mk_bars(datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc), 17, 86400, 250.0, symbol="AAPL", tf="1d")
    closed_only_seen: list[bool] = []

    class FakeArchive:
        def get_status(self, _sym):
            return {"ready": True}

        async def load_bars(self, **_kwargs):
            return arch_nov, {"source": "yahoo_archive"}

    class FakeRouter:
        archive = FakeArchive()

        async def get_bars(self, _sym, *, timeframe, limit, closed_only, cache_ttl_seconds):
            closed_only_seen.append(closed_only)
            return live_dec, "yahoo"

    sig_ep = int(live_dec[-1].timestamp.timestamp())
    padded, vis, src = await load_cockpit_window_bars(
        FakeRouter(),  # type: ignore[arg-type]
        symbol="AAPL",
        timeframe="1d",
        entry_epoch=sig_ep,
        exit_epoch=sig_ep,
        is_live=False,
    )
    assert closed_only_seen == [False]
    assert vis and int(vis[-1].timestamp.timestamp()) == sig_ep
    # 30+ gün kopukluk nedeniyle eski Kasım arşivi yapıştırılmamış olmalı
    assert int(padded[0].timestamp.timestamp()) >= int(live_dec[0].timestamp.timestamp())
    assert "archive" not in src


def test_backtest_bars_window_includes_long_trade_entry_and_exit(temp_db, sim_clock):
    """87+ saat süren uzun bir 5M işlemde hem entry_time hem exit_time görünür pencerede gelmeli."""
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    # 1600 adet 5M bar (~5.5 gün) oluştur
    t0 = datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)
    synth_5m = _mk_bars(t0, 1600, 300, 1.2500, symbol="GBPUSD", tf="5m")
    entry_bar = synth_5m[400]
    exit_bar = synth_5m[1450]  # 1050 bar = 87.5 saat sonra!
    entry_ep = int(entry_bar.timestamp.timestamp())
    exit_ep = int(exit_bar.timestamp.timestamp())
    center_ep = (entry_ep + exit_ep) // 2

    async def fake_load_bars(*, symbol, timeframe, start_date=None, end_date=None, **_kwargs):
        seq = [
            b
            for b in synth_5m
            if (start_date is None or b.timestamp >= start_date)
            and (end_date is None or b.timestamp <= end_date)
        ]
        return seq, {"source": "histdata_4y"}

    with TestClient(app) as client:
        app.state.ctx.router.archive.load_bars = fake_load_bars  # type: ignore[method-assign]
        resp = client.get(
            "/api/v1/backtest/bars-window",
            params={
                "symbol": "GBPUSD",
                "timeframe": "5m",
                "center_time": center_ep,
                "entry_time": entry_ep,
                "exit_time": exit_ep,
                "strategy_id": "bos_fvg_retest",
            },
        )
        assert resp.status_code == 200
        payload = resp.json()
        times = [b["time"] for b in payload["bars"]]
        assert len(times) > 0
        assert times[0] <= entry_ep <= times[-1], "Giriş mumu görünür pencere dışında kaldı!"
        assert times[0] <= exit_ep <= times[-1], "Çıkış mumu görünür pencere dışında kaldı!"
