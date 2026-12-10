"""Dinamik Yeni Parite ve Eksik Veri Tamamlama Servisi (SymbolDataHydrator).

İzleme listesine yeni bir parite eklendiğinde veya mevcut paritelerde eksik/bayat veri
tespit edildiğinde 4 katmanlı otomatik sağlık denetimi ve artımlı tamamlama yürütür:
1. Enstrüman & Para Birimi Profili (`instruments.py`)
2. Canlı Veri Akışı & Başlangıç Bar Isıtması (`MarketDataRouter`)
3. 4 Yıllık Tarihsel Arşiv Eksik Yıl/Ay Tamamlaması (`HistoricalArchiveStore.sync_missing`)
4. Dinamik Ülke Bazlı Ekonomik Haber & Resmi Tatil Senkronizasyonu (`EconomicCalendarService` + `market_calendar`)
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from app.backend.common.clock import Clock, SystemClock
from app.backend.common.instruments import (
    infer_instrument_spec,
    normalize_symbol,
    required_currencies_for_symbols,
)
from app.backend.common.market_calendar import (
    SUPPORTED_STATIC_HOLIDAY_CURRENCIES,
    dynamic_holidays_summary,
)
from app.backend.engine.news_calendar import EconomicCalendarService
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager

logger = logging.getLogger(__name__)

EventHook = Callable[[str, dict[str, Any]], Awaitable[None] | None]


class SymbolDataHydrator:
    def __init__(
        self,
        router: MarketDataRouter,
        news_guard: EconomicCalendarService,
        db: DatabaseManager,
        clock: Clock | None = None,
        on_event: EventHook | None = None,
        auto_schedule_enabled: bool = False,
    ) -> None:
        self.router = router
        self.news_guard = news_guard
        self.db = db
        self.clock = clock or SystemClock()
        self.on_event = on_event
        self.auto_schedule_enabled = auto_schedule_enabled

        self._active_tasks: dict[str, asyncio.Task[Any]] = {}
        self._symbol_locks: dict[str, asyncio.Lock] = {}
        self._calendar_lock = asyncio.Lock()
        self._last_results: dict[str, dict[str, Any]] = {}

    def _lock_for(self, symbol: str) -> asyncio.Lock:
        norm = normalize_symbol(symbol)
        if norm not in self._symbol_locks:
            self._symbol_locks[norm] = asyncio.Lock()
        return self._symbol_locks[norm]

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        if self.on_event is None:
            return
        try:
            res = self.on_event(event, payload)
            if asyncio.iscoroutine(res):
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(res)
                except RuntimeError:
                    pass
        except Exception:
            pass

    def inspect_symbol(
        self,
        symbol: str,
        *,
        years: int = 4,
        stale_days: int = 3,
        news_stale_days: int = 30,
    ) -> dict[str, Any]:
        """Tek sembol için 4 katmanlı eksik veri ve tazelik raporu üretir (ağ çağrısı yok)."""
        norm = normalize_symbol(symbol)
        now = self.clock.now()
        spec = infer_instrument_spec(norm)
        tick = self.router.get_cached_tick(norm, max_age_seconds=300.0)
        archive_cov = self.router.archive.inspect_missing_coverage(
            norm,
            years=years,
            stale_days=stale_days,
            now_utc=now,
        )
        req_ccys = required_currencies_for_symbols([norm])
        missing_news_ccys = self.news_guard.get_missing_currencies(
            req_ccys,
            stale_days=news_stale_days,
            now_utc=now,
        )
        dyn_summary = dynamic_holidays_summary()
        dyn_ccys = set(dyn_summary["currencies"])
        missing_holiday_ccys = [
            c
            for c in req_ccys
            if c not in SUPPORTED_STATIC_HOLIDAY_CURRENCIES and c not in dyn_ccys
        ]
        needs_hydration = bool(
            archive_cov["needs_sync"] or missing_news_ccys or missing_holiday_ccys
        )
        task = self._active_tasks.get(norm)
        syncing = bool(task is not None and not task.done())

        return {
            "symbol": norm,
            "asset_class": spec.asset_class.value,
            "provider": spec.provider,
            "currencies": req_ccys,
            "signal_ttl_min": spec.signal_ttl_min,
            "live_tick_ok": tick is not None,
            "archive": archive_cov,
            "news": {
                "required_currencies": req_ccys,
                "missing_currencies": missing_news_ccys,
                "ready": len(missing_news_ccys) == 0,
            },
            "holidays": {
                "static_covered": [c for c in req_ccys if c in SUPPORTED_STATIC_HOLIDAY_CURRENCIES],
                "dynamic_covered": [c for c in req_ccys if c in dyn_ccys],
                "missing_currencies": missing_holiday_ccys,
                "ready": len(missing_holiday_ccys) == 0,
            },
            "needs_hydration": needs_hydration,
            "syncing": syncing,
            "last_hydration": self._last_results.get(norm),
        }

    def inspect_all(
        self,
        symbols: list[str] | None = None,
        *,
        years: int = 4,
    ) -> dict[str, Any]:
        target_symbols = (
            [normalize_symbol(s) for s in symbols]
            if symbols is not None
            else self.db.get_watchlist()
        )
        items = [self.inspect_symbol(s, years=years) for s in target_symbols]
        missing_symbols = [it["symbol"] for it in items if it["needs_hydration"]]
        return {
            "checked_at": self.clock.now().isoformat(),
            "symbols_count": len(items),
            "missing_count": len(missing_symbols),
            "missing_symbols": missing_symbols,
            "news_status": self.news_guard.status(),
            "holidays_cache": dynamic_holidays_summary(),
            "items": items,
        }

    async def hydrate_symbol(
        self,
        symbol: str,
        *,
        years: int = 4,
        include_archive: bool = True,
        include_calendar: bool = True,
        include_live: bool = True,
    ) -> dict[str, Any]:
        """Tek bir sembolün yalnızca eksik verilerini idempotent biçimde tamamlar."""
        norm = normalize_symbol(symbol)
        async with self._lock_for(norm):
            started = self.clock.now()
            before = self.inspect_symbol(norm, years=years)
            actions: list[str] = []
            errors: list[str] = []

            self._emit(
                "data_hydration",
                {
                    "symbol": norm,
                    "status": "running",
                    "missing_chunks": before["archive"]["missing_chunks"],
                    "missing_currencies": before["news"]["missing_currencies"],
                },
            )

            # 1. Canlı WS aboneliği ve başlangıç bar ısıtma
            if include_live:
                try:
                    await self.router.ensure_subscribed([norm])
                    actions.append("ws_subscribed")
                except Exception as exc:
                    errors.append(f"ws_subscribe: {exc}")

            # 2. Eksik para birimi makro haber & resmi tatil senkronizasyonu
            if include_calendar:
                req_ccys = before["currencies"]
                missing_ccys = list(
                    dict.fromkeys(
                        before["news"]["missing_currencies"]
                        + before["holidays"]["missing_currencies"]
                    )
                )
                if missing_ccys:
                    async with self._calendar_lock:
                        try:
                            await self.news_guard.sync_for_currencies(
                                missing_ccys,
                                years=years,
                                live_only=False,
                            )
                            actions.append(f"calendar_synced:{','.join(missing_ccys)}")
                        except Exception as exc:
                            errors.append(f"calendar_sync: {exc}")
                elif req_ccys:
                    actions.append("calendar_up_to_date")

            # 3. 4 yıllık tarihsel arşiv eksik yıl/ay tamamlama
            if include_archive:
                if before["archive"]["needs_sync"]:
                    try:
                        await self.router.archive.sync_missing(
                            norm,
                            years=years,
                            now_utc=self.clock.now(),
                        )
                        actions.append("archive_synced")
                    except Exception as exc:
                        errors.append(f"archive_sync: {exc}")
                else:
                    actions.append("archive_up_to_date")

            after = self.inspect_symbol(norm, years=years)
            result = {
                "symbol": norm,
                "status": "error" if errors else "done",
                "started_at": started.isoformat(),
                "finished_at": self.clock.now().isoformat(),
                "actions": actions,
                "errors": errors,
                "before_needs_hydration": before["needs_hydration"],
                "after_needs_hydration": after["needs_hydration"],
                "health": after,
            }
            self._last_results[norm] = {
                "status": result["status"],
                "finished_at": result["finished_at"],
                "actions": actions,
                "errors": errors,
            }
            self._emit("data_hydration", result)
            return result

    async def hydrate_symbols(
        self,
        symbols: list[str] | None = None,
        *,
        years: int = 4,
        include_archive: bool = True,
        include_calendar: bool = True,
        include_live: bool = True,
    ) -> dict[str, Any]:
        """İzleme listesindeki tüm paritelerin eksik verilerini sırayla tamamlar."""
        target = (
            [normalize_symbol(s) for s in symbols]
            if symbols is not None
            else self.db.get_watchlist()
        )
        unique_target = list(dict.fromkeys(target))
        results: list[dict[str, Any]] = []
        for sym in unique_target:
            res = await self.hydrate_symbol(
                sym,
                years=years,
                include_archive=include_archive,
                include_calendar=include_calendar,
                include_live=include_live,
            )
            results.append(res)
        return {
            "synced_at": self.clock.now().isoformat(),
            "symbols": unique_target,
            "results": results,
            "health": self.inspect_all(unique_target, years=years),
        }

    def schedule_hydration(
        self,
        symbols: list[str],
        *,
        years: int = 4,
        include_archive: bool = True,
        include_calendar: bool = True,
        force_schedule: bool = False,
    ) -> list[str]:
        """
        Eksik verisi olan semboller için arka planda tekilleştirilmiş tamamlama görevi başlatır.
        `auto_schedule_enabled=False` iken (örn. izole birim testleri) ağ görevi başlatmaz.
        """
        if not force_schedule and not self.auto_schedule_enabled:
            return []
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return []

        scheduled: list[str] = []
        for raw_sym in symbols:
            norm = normalize_symbol(raw_sym)
            existing = self._active_tasks.get(norm)
            if existing is not None and not existing.done():
                scheduled.append(norm)
                continue
            health = self.inspect_symbol(norm, years=years)
            if not health["needs_hydration"]:
                continue

            async def _run(s: str = norm) -> None:
                try:
                    await self.hydrate_symbol(
                        s,
                        years=years,
                        include_archive=include_archive,
                        include_calendar=include_calendar,
                    )
                except Exception as exc:
                    logger.debug("Arka plan veri tamamlama hatası (%s): %s", s, exc)

            task = loop.create_task(_run(), name=f"hydrate_{norm}")
            self._active_tasks[norm] = task
            scheduled.append(norm)
        return scheduled

    async def cancel_all(self) -> None:
        tasks = [t for t in self._active_tasks.values() if not t.done()]
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._active_tasks.clear()
