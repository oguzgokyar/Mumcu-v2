"""Faz 2 testleri: Biquote WS çerçeve/alias/bayatlık, CSV sağlayıcı ve Router."""

from __future__ import annotations

import json
import time

import pytest

from app.backend.providers.biquote_ws import RS, BiquoteWebSocketClient
from app.backend.providers.csv_provider import CsvProvider
from app.backend.providers.router import MarketDataRouter


@pytest.mark.asyncio
async def test_biquote_ws_frame_alias_and_staleness():
    received = []

    def on_tick(tick):
        received.append(tick)

    client = BiquoteWebSocketClient(symbols=["XAUUSD", "NAS100"], on_tick=on_tick)
    assert "USTEC" in client._symbols
    assert "XAUUSD" in client._symbols

    frame = (
        json.dumps(
            {
                "type": 1,
                "target": "ReceiveTick",
                "arguments": [{"symbol": "USTEC", "bid": 20500.0, "ask": 20502.0}],
            }
        )
        + RS
    )
    await client._process_frame(frame)

    tick_ustec = client.get_latest_tick("USTEC", max_age_seconds=15.0)
    tick_nas = client.get_latest_tick("NAS100", max_age_seconds=15.0)
    assert tick_ustec is not None and tick_nas is not None
    assert tick_ustec.mid == 20501.0
    assert tick_nas.mid == 20501.0
    assert tick_nas.spread_pips == 2.0
    assert len(received) >= 2

    # Bayatlık koruması
    client._ticks["USTEC"].epoch = time.time() - 30.0
    assert client.get_latest_tick("USTEC", max_age_seconds=15.0) is None


@pytest.mark.asyncio
async def test_csv_provider_reads_sample_eurusd():
    provider = CsvProvider()
    files = provider.list_csv_files()
    assert any("EURUSD_15M.csv" in f["name"] for f in files)

    bars = await provider.fetch_bars("EURUSD", timeframe="15m", limit=200)
    assert len(bars) == 200
    assert bars[0].timestamp < bars[-1].timestamp
    assert all(b.high >= b.low for b in bars)


@pytest.mark.asyncio
async def test_router_csv_source_and_cache():
    router = MarketDataRouter()
    bars, src = await router.get_bars("EURUSD", timeframe="15m", limit=120, source="csv")
    assert src == "csv"
    assert len(bars) == 120

    # İkinci çağrı önbellekten dönmeli
    bars2, src2 = await router.get_bars("EURUSD", timeframe="15m", limit=120, source="csv")
    assert src2 == "cache"
    assert len(bars2) == 120
