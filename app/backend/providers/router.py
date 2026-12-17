"""Pluggable veri sağlayıcı yönlendiricisi, kısa süreli bar önbelleği ve fiyat önceliği."""

from __future__ import annotations

import asyncio
import time
from typing import Literal

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import AssetClass, OHLCVBar, Tick
from app.backend.providers.biquote_rest import BiquoteRestProvider
from app.backend.providers.biquote_ws import BiquoteWebSocketClient, TickCallback
from app.backend.providers.csv_provider import CsvProvider
from app.backend.providers.historical_archive import HistoricalArchiveStore
from app.backend.providers.yahoo_provider import YahooFinanceProvider


class MarketDataRouter:
    def __init__(
        self,
        biquote_ws: BiquoteWebSocketClient | None = None,
        biquote_rest: BiquoteRestProvider | None = None,
        yahoo: YahooFinanceProvider | None = None,
        csv: CsvProvider | None = None,
        archive: HistoricalArchiveStore | None = None,
        on_tick: TickCallback | None = None,
    ) -> None:
        self.biquote_ws = biquote_ws or BiquoteWebSocketClient(on_tick=on_tick)
        self.biquote_rest = biquote_rest or BiquoteRestProvider()
        self.yahoo = yahoo or YahooFinanceProvider()
        self.csv = csv or CsvProvider()
        self.archive = archive or HistoricalArchiveStore(
            biquote_rest=self.biquote_rest,
            yahoo=self.yahoo,
        )
        self._bar_cache: dict[tuple[str, str, str], tuple[float, int, list[OHLCVBar]]] = {}
        self._quote_cache: dict[str, Tick] = {}
        self._inflight_bars: dict[tuple[str, str, str], tuple[int, asyncio.Task[tuple[list[OHLCVBar], str]]]] = {}

    def start_ws(self, symbols: list[str]) -> None:
        biquote_syms = [
            normalize_symbol(s)
            for s in symbols
            if infer_instrument_spec(s).provider == "biquote"
        ]
        for s in biquote_syms:
            self.biquote_ws._symbols.add(self.biquote_ws._to_wire_symbol(s))
        self.biquote_ws.start()

    async def stop_ws(self) -> None:
        await self.biquote_ws.stop()

    async def aclose(self) -> None:
        if hasattr(self.biquote_rest, "aclose"):
            await self.biquote_rest.aclose()
        if hasattr(self.yahoo, "aclose"):
            await self.yahoo.aclose()

    async def ensure_subscribed(self, symbols: list[str]) -> None:
        biquote_syms = [
            normalize_symbol(s)
            for s in symbols
            if infer_instrument_spec(s).provider == "biquote"
        ]
        if biquote_syms:
            await self.biquote_ws.ensure_subscribed(biquote_syms)

    def get_cached_tick(self, symbol: str, max_age_seconds: float = 15.0) -> Tick | None:
        """Hızlı yol: önce taze Biquote WS tick, sonra taze quote cache."""
        norm = normalize_symbol(symbol)
        ws_tick = self.biquote_ws.get_latest_tick(norm, max_age_seconds=max_age_seconds)
        if ws_tick is not None:
            return ws_tick
        cached = self._quote_cache.get(norm)
        if cached is not None and (max_age_seconds <= 0 or (time.time() - cached.epoch) <= max_age_seconds):
            return cached
        return None

    async def get_realtime_tick(
        self,
        symbol: str,
        max_age_seconds: float = 15.0,
        allow_fallback_cache: bool = False,
    ) -> Tick | None:
        """
        Fiyat önceliği (Blueprint §5.3 uyarlaması):
        1. Taze Biquote WS tick (<max_age_seconds)
        2. Varlık sağlayıcısından canlı REST kotasyonu (Biquote -> Yahoo fallback)
        3. allow_fallback_cache=True ise son bilinen quote cache
        """
        norm = normalize_symbol(symbol)
        ws_tick = self.biquote_ws.get_latest_tick(norm, max_age_seconds=max_age_seconds)
        if ws_tick is not None:
            self._quote_cache[norm] = ws_tick
            return ws_tick

        spec = infer_instrument_spec(norm)
        tick: Tick | None = None
        if spec.provider == "biquote":
            tick = await self.biquote_rest.fetch_quote(norm)
            if tick is None:
                tick = await self.yahoo.fetch_quote(norm)
        else:
            tick = await self.yahoo.fetch_quote(norm)

        if tick is not None:
            self._quote_cache[norm] = tick
            return tick

        if allow_fallback_cache:
            return self._quote_cache.get(norm)
        return None

    async def get_bars(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 300,
        closed_only: bool = False,
        source: Literal["auto", "biquote", "yahoo", "csv"] = "auto",
        csv_name: str | None = None,
        cache_ttl_seconds: float = 12.0,
    ) -> tuple[list[OHLCVBar], str]:
        """Barları getirir ve hangi kaynaktan geldiğini döndürür."""
        norm = normalize_symbol(symbol)
        tf = timeframe.lower()
        cache_key = (norm, tf, f"{source}:{csv_name or ''}")
        now = time.time()

        def _slice_bars(raw_bars: list[OHLCVBar]) -> list[OHLCVBar]:
            sliced = raw_bars[-limit:] if len(raw_bars) > limit else list(raw_bars)
            if closed_only and sliced and sliced[-1].is_open:
                return sliced[:-1]
            return sliced

        if cache_ttl_seconds > 0 and cache_key in self._bar_cache:
            ts, cached_limit, cached_bars = self._bar_cache[cache_key]
            if (now - ts) <= cache_ttl_seconds and cached_bars and (
                cached_limit >= limit or len(cached_bars) >= limit
            ):
                return _slice_bars(cached_bars), "cache"

        # Singleflight: aynı (symbol, tf, source) için eşzamanlı dış API çağrılarını birleştir
        if cache_ttl_seconds > 0:
            existing_entry = self._inflight_bars.get(cache_key)
            if existing_entry is not None:
                req_limit, existing_task = existing_entry
                if not existing_task.done() and req_limit >= limit:
                    raw_bars, used_src = await asyncio.shield(existing_task)
                    return _slice_bars(raw_bars), used_src

            async def _fetch_once() -> tuple[list[OHLCVBar], str]:
                return await self._fetch_bars_uncached(norm, tf, limit=limit, source=source, csv_name=csv_name, cache_key=cache_key)

            task = asyncio.create_task(_fetch_once())
            self._inflight_bars[cache_key] = (limit, task)
            try:
                raw_bars, used_src = await asyncio.shield(task)
            finally:
                cur = self._inflight_bars.get(cache_key)
                if cur is not None and cur[1] is task:
                    self._inflight_bars.pop(cache_key, None)
            return _slice_bars(raw_bars), used_src

        raw_bars, used_src = await self._fetch_bars_uncached(norm, tf, limit=limit, source=source, csv_name=csv_name, cache_key=cache_key)
        return _slice_bars(raw_bars), used_src

    async def _fetch_bars_uncached(
        self,
        norm: str,
        tf: str,
        *,
        limit: int,
        source: Literal["auto", "biquote", "yahoo", "csv"],
        csv_name: str | None,
        cache_key: tuple[str, str, str],
    ) -> tuple[list[OHLCVBar], str]:
        now = time.time()
        spec = infer_instrument_spec(norm)
        bars: list[OHLCVBar] = []
        used_source = source

        if source == "csv":
            bars = await self.csv.fetch_bars(norm, tf, limit=limit, closed_only=False, csv_name=csv_name)
            used_source = "csv"
        elif source == "biquote":
            bars = await self.biquote_rest.fetch_bars(norm, tf, limit=limit, closed_only=False)
            used_source = "biquote"
        elif source == "yahoo":
            bars = await self.yahoo.fetch_bars(norm, tf, limit=limit, closed_only=False)
            used_source = "yahoo"
        else:
            # auto: FX/Emtia/Endeks için Biquote -> Yahoo -> CSV yedek zinciri; hisse için Yahoo
            if spec.provider == "biquote":
                bars = await self.biquote_rest.fetch_bars(norm, tf, limit=limit, closed_only=False)
                used_source = "biquote"
                if not bars:
                    bars = await self.yahoo.fetch_bars(norm, tf, limit=limit, closed_only=False)
                    used_source = "yahoo"
            else:
                bars = await self.yahoo.fetch_bars(norm, tf, limit=limit, closed_only=False)
                used_source = "yahoo"

            if not bars and spec.asset_class != AssetClass.STOCK:
                bars = await self.csv.fetch_bars(norm, tf, limit=limit, closed_only=False, csv_name=csv_name)
                if bars:
                    used_source = "csv"

        if bars:
            prev = self._bar_cache.get(cache_key)
            if prev is None or (now - prev[0]) > 2.0 or limit >= prev[1] or len(bars) >= len(prev[2]):
                self._bar_cache[cache_key] = (now, limit, list(bars))
            # Quote cache boşsa son mum kapanışıyla yedek bilgi tut (kararlarda tazelik kontrolü ayrıdır)
            if norm not in self._quote_cache:
                last = bars[-1]
                self._quote_cache[norm] = Tick(
                    symbol=norm,
                    bid=last.close,
                    ask=last.close,
                    mid=last.close,
                    source=f"{used_source}_bar",
                    timestamp=last.timestamp,
                    epoch=now - 30.0,  # taze WS olmadığını işaretle
                )

        return bars, used_source

    def status(self) -> dict[str, object]:
        return {
            "biquote_ws_connected": self.biquote_ws.connected,
            "biquote_ws_error": self.biquote_ws.last_error,
            "subscribed_symbols": sorted(self.biquote_ws._symbols),
            "fresh_ticks": len(self.biquote_ws.all_ticks(max_age_seconds=30.0)),
        }
