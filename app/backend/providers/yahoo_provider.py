"""Yahoo Finance Chart API sağlayıcısı (hisse senetleri + FX/Emtia yedek kaynağı).

Ekstra ağır bağımlılık olmadan doğrudan async httpx ile çalışır.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import httpx

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import OHLCVBar, Tick
from app.backend.providers.base import MarketDataProvider

logger = logging.getLogger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"

YAHOO_SYMBOL_MAP: dict[str, str] = {
    "XAUUSD": "GC=F",
    "XAGUSD": "SI=F",
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
    "NAS100": "^NDX",
    "USTEC": "^NDX",
    "US30": "^DJI",
    "SPX500": "^GSPC",
}

YAHOO_INTERVAL_RANGE: dict[str, tuple[str, str]] = {
    "1m": ("1m", "5d"),
    "5m": ("5m", "1mo"),
    "15m": ("15m", "1mo"),
    "30m": ("30m", "1mo"),
    "1h": ("60m", "3mo"),
    "4h": ("60m", "6mo"),
    "1d": ("1d", "2y"),
}


class YahooFinanceProvider(MarketDataProvider):
    name = "yahoo"

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout
        self._headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None

    def _get_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                headers=self._headers,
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
    def to_yahoo_ticker(symbol: str) -> str:
        norm = normalize_symbol(symbol)
        return YAHOO_SYMBOL_MAP.get(norm, norm)

    async def fetch_bars(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 300,
        closed_only: bool = False,
    ) -> list[OHLCVBar]:
        norm = normalize_symbol(symbol)
        ticker = self.to_yahoo_ticker(norm)
        tf = timeframe.lower()
        y_interval, y_range = YAHOO_INTERVAL_RANGE.get(tf, ("15m", "1mo"))
        url = YAHOO_CHART_URL.format(ticker=ticker)

        try:
            client = self._get_client()
            resp = await client.get(url, params={"interval": y_interval, "range": y_range})
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.debug("Yahoo OHLC hatası (%s -> %s): %s", norm, ticker, exc)
            return []

        result_list = (data.get("chart") or {}).get("result") or []
        if not result_list:
            return []

        res = result_list[0]
        timestamps = res.get("timestamp") or []
        quotes = ((res.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quotes.get("open") or []
        highs = quotes.get("high") or []
        lows = quotes.get("low") or []
        closes = quotes.get("close") or []
        volumes = quotes.get("volume") or []

        raw_bars: list[OHLCVBar] = []
        for idx, ts in enumerate(timestamps):
            try:
                o, h, l, c = opens[idx], highs[idx], lows[idx], closes[idx]
                v = volumes[idx] if idx < len(volumes) else 0
            except IndexError:
                continue
            if None in (o, h, l, c):
                continue
            high_v = max(float(o), float(h), float(l), float(c))
            low_v = min(float(o), float(h), float(l), float(c))
            raw_bars.append(
                OHLCVBar(
                    symbol=norm,
                    timeframe=tf,
                    timestamp=datetime.fromtimestamp(int(ts), tz=timezone.utc),
                    open=float(o),
                    high=high_v,
                    low=low_v,
                    close=float(c),
                    volume=float(v or 0.0),
                    is_open=False,
                )
            )

        if raw_bars:
            raw_bars = _merge_spurious_trailing_snapshot(raw_bars, tf)

        if tf == "4h" and raw_bars:
            raw_bars = _resample_4h_session(raw_bars, norm)

        if len(raw_bars) > limit:
            raw_bars = raw_bars[-limit:]

        if raw_bars:
            raw_bars[-1].is_open = True
            if closed_only:
                raw_bars = raw_bars[:-1]
        return raw_bars

    async def fetch_quote(self, symbol: str) -> Tick | None:
        norm = normalize_symbol(symbol)
        ticker = self.to_yahoo_ticker(norm)
        url = YAHOO_CHART_URL.format(ticker=ticker)
        try:
            client = self._get_client()
            resp = await client.get(url, params={"interval": "1m", "range": "1d"})
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.debug("Yahoo quote hatası (%s): %s", norm, exc)
            return None

        result_list = (data.get("chart") or {}).get("result") or []
        if not result_list:
            return None

        meta = result_list[0].get("meta") or {}
        price = meta.get("regularMarketPrice") or meta.get("previousClose")
        if price is None:
            return None
        p = float(price)
        spec = infer_instrument_spec(norm)
        now_epoch = time.time()
        return Tick(
            symbol=norm,
            bid=p,
            ask=p,
            mid=p,
            spread_raw=0.0,
            spread_pips=0.0,
            high=float(meta["regularMarketDayHigh"]) if meta.get("regularMarketDayHigh") else None,
            low=float(meta["regularMarketDayLow"]) if meta.get("regularMarketDayLow") else None,
            source="yahoo_rest",
            timestamp=datetime.fromtimestamp(now_epoch, tz=timezone.utc),
            epoch=now_epoch,
        )


_TF_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 3600,  # 4h kaynağı Yahoo 60m barlarıdır
    "1d": 86400,
}


def _merge_spurious_trailing_snapshot(bars: list[OHLCVBar], tf: str) -> list[OHLCVBar]:
    """
    Yahoo Finance seans içi API'si son anlık görüntüyü (örn. 10:30 ardından 10:49 veya
    20:30 ardından 21:00 kapanış anı) ayrı bir bar olarak döndürebilir.
    Son iki bar arasındaki fark beklenen periyottan küçükse son snapshot'ı önceki açık barla birleştirir.
    """
    if len(bars) < 2 or tf == "1d":
        return bars
    expected = _TF_SECONDS.get(tf, 0)
    if expected <= 0:
        return bars
    prev_b = bars[-2]
    last_b = bars[-1]
    delta = (last_b.timestamp - prev_b.timestamp).total_seconds()
    if 0 <= delta < expected:
        merged = prev_b.model_copy(
            update={
                "high": max(prev_b.high, last_b.high),
                "low": min(prev_b.low, last_b.low),
                "close": last_b.close,
                "volume": max(prev_b.volume, last_b.volume) if delta == 0 else (prev_b.volume + last_b.volume),
                "is_open": True,
            }
        )
        return [*bars[:-2], merged]
    return bars


def _resample_4h_session(bars_1h: list[OHLCVBar], symbol: str) -> list[OHLCVBar]:
    """
    Hisse ve 1H Yahoo barlarını TradingView uyumlu seans bazlı 4H bloklarına gruplar:
    - Her borsa işlem günündeki ilk seans mumundan başlayarak 4'er saatlik bloklar (örn. BIST 07:00/11:00 UTC,
      ABD 13:30/17:30 veya 14:30/18:30 UTC). Böylece yarım/cüce 4H mumlar oluşmaz.
    - 24 saat açık enstrümanlarda (FX/Emtia fallback) UTC 4H hizalaması korunur.
    """
    if not bars_1h:
        return []
    spec = infer_instrument_spec(symbol)
    if spec.asset_class.value != "stock":
        return _resample_4h_utc(bars_1h, symbol)

    # Hisse senedi: her işlem gününün ilk barından başlayarak ardışık 4 saatlik gruplar
    by_day: dict[str, list[OHLCVBar]] = {}
    for b in bars_1h:
        day_key = b.timestamp.strftime("%Y-%m-%d")
        by_day.setdefault(day_key, []).append(b)

    out: list[OHLCVBar] = []
    for day_key in sorted(by_day):
        day_bars = sorted(by_day[day_key], key=lambda x: x.timestamp)
        anchor = int(day_bars[0].timestamp.timestamp())
        buckets: dict[int, list[OHLCVBar]] = {}
        for b in day_bars:
            ep = int(b.timestamp.timestamp())
            slot = max(0, (ep - anchor) // 14400)
            bucket_ts = anchor + slot * 14400
            buckets.setdefault(bucket_ts, []).append(b)
        for key in sorted(buckets):
            grp = buckets[key]
            out.append(
                OHLCVBar(
                    symbol=symbol,
                    timeframe="4h",
                    timestamp=datetime.fromtimestamp(key, tz=timezone.utc),
                    open=grp[0].open,
                    high=max(x.high for x in grp),
                    low=min(x.low for x in grp),
                    close=grp[-1].close,
                    volume=sum(x.volume for x in grp),
                    is_open=False,
                )
            )
    return out


def _resample_4h_utc(bars_1h: list[OHLCVBar], symbol: str) -> list[OHLCVBar]:
    buckets: dict[int, list[OHLCVBar]] = {}
    for b in bars_1h:
        epoch = int(b.timestamp.timestamp())
        bucket_epoch = (epoch // 14400) * 14400
        buckets.setdefault(bucket_epoch, []).append(b)
    out: list[OHLCVBar] = []
    for key in sorted(buckets):
        grp = buckets[key]
        out.append(
            OHLCVBar(
                symbol=symbol,
                timeframe="4h",
                timestamp=datetime.fromtimestamp(key, tz=timezone.utc),
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
                is_open=False,
            )
        )
    return out
