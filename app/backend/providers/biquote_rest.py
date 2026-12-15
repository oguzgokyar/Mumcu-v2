"""Biquote.io REST OHLC & anlık kotasyon sağlayıcısı."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from app.backend.common.instruments import SYMBOL_ALIAS_MAP, infer_instrument_spec, normalize_symbol
from app.backend.common.types import OHLCVBar, Tick
from app.backend.providers.base import MarketDataProvider

logger = logging.getLogger(__name__)

BIQUOTE_BASE = "https://biquote.io/api"
INTERVAL_MAP = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
}


class BiquoteRestProvider(MarketDataProvider):
    name = "biquote"

    def __init__(self, base_url: str = BIQUOTE_BASE, timeout: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            )
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            try:
                await self._client.aclose()
            except Exception:
                pass
        self._client = None
        self._client_loop = None

    @staticmethod
    def _wire_symbol(symbol: str) -> str:
        norm = normalize_symbol(symbol)
        return SYMBOL_ALIAS_MAP.get(norm, norm)

    async def fetch_quote(self, symbol: str) -> Tick | None:
        norm = normalize_symbol(symbol)
        wire = self._wire_symbol(norm)
        url = f"{self.base_url}/{wire}"
        try:
            client = self._get_client()
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.debug("Biquote quote hatası (%s): %s", norm, exc)
            return None

        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict):
            return None

        bid = _safe_float(data.get("bid") or data.get("price") or data.get("close") or data.get("last"))
        ask = _safe_float(data.get("ask") or bid)
        if bid is None:
            return None
        ask = ask if ask is not None else bid
        mid = (bid + ask) / 2.0
        spec = infer_instrument_spec(norm)
        spread_raw = max(0.0, ask - bid)
        now_epoch = time.time()
        return Tick(
            symbol=norm,
            bid=bid,
            ask=ask,
            mid=mid,
            spread_raw=spread_raw,
            spread_pips=round(spread_raw / spec.pip_size, 2) if spec.pip_size > 0 else 0.0,
            high=_safe_float(data.get("high")),
            low=_safe_float(data.get("low")),
            source="biquote_rest",
            timestamp=datetime.fromtimestamp(now_epoch, tz=timezone.utc),
            epoch=now_epoch,
        )

    async def fetch_bars(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 300,
        closed_only: bool = False,
    ) -> list[OHLCVBar]:
        norm = normalize_symbol(symbol)
        wire = self._wire_symbol(norm)
        interval = INTERVAL_MAP.get(timeframe.lower(), "15m")
        url = f"{self.base_url}/{wire}/ohlc"
        try:
            client = self._get_client()
            resp = await client.get(url, params={"interval": interval, "limit": limit})
            resp.raise_for_status()
            raw = resp.json()
        except Exception as exc:
            logger.debug("Biquote OHLC hatası (%s %s): %s", norm, interval, exc)
            return []

        rows = raw.get("bars", raw.get("data", raw)) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return []

        bars: list[OHLCVBar] = []
        for item in rows:
            bar = _parse_bar(norm, interval, item)
            if bar is not None:
                bars.append(bar)

        bars.sort(key=lambda b: b.timestamp)
        if bars:
            if not any(b.is_open for b in bars):
                bars[-1].is_open = True
            if closed_only:
                bars = [b for b in bars if not b.is_open]
        return bars


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _parse_timestamp(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(val, str):
        s = val.strip()
        if s.isdigit():
            return _parse_timestamp(float(s))
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _parse_bar(symbol: str, timeframe: str, item: Any) -> OHLCVBar | None:
    if isinstance(item, dict):
        ts = _parse_timestamp(
            item.get("openTime")
            or item.get("time")
            or item.get("timestamp")
            or item.get("t")
            or item.get("date")
        )
        o = _safe_float(item.get("open") if "open" in item else item.get("o"))
        h = _safe_float(item.get("high") if "high" in item else item.get("h"))
        l = _safe_float(item.get("low") if "low" in item else item.get("l"))
        c = _safe_float(item.get("close") if "close" in item else item.get("c"))
        vol_raw = _safe_float(item.get("volume") if "volume" in item else item.get("v")) or 0.0
        tick_vol = _safe_float(item.get("tickVolume")) or 0.0
        v = vol_raw if vol_raw > 0 else tick_vol
        is_open = bool(item.get("isOpen", False))
    elif isinstance(item, (list, tuple)) and len(item) >= 5:
        ts = _parse_timestamp(item[0])
        o, h, l, c = _safe_float(item[1]), _safe_float(item[2]), _safe_float(item[3]), _safe_float(item[4])
        v = _safe_float(item[5]) if len(item) > 5 else 0.0
        is_open = False
    else:
        return None

    if ts is None or o is None or h is None or l is None or c is None:
        return None
    if h < l:
        h, l = max(o, h, l, c), min(o, h, l, c)
    return OHLCVBar(
        symbol=symbol,
        timeframe=timeframe,
        timestamp=ts,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=v or 0.0,
        is_open=is_open,
    )
