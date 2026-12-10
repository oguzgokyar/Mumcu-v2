"""TradingView Ekonomik Takvim Servisi (Canlı + 4 Yıllık Tarihsel Arşiv).

- Geçerli TLS ile doğrudan https://economic-calendar.tradingview.com/events üzerinden
  US, EU, GB, JP yüksek etkili (importance == 1) makro haberleri (NFP, CPI, FOMC, ECB...) çeker.
- 4 yıllık arşiv yerel Parquet dosyasına kaydedilir (data/historical/economic_calendar_4y.parquet)
  ve hem canlı otopilot hem 4 yıllık backtest motoru tarafından kullanılır.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from app.backend.common.instruments import (
    CURRENCY_TO_COUNTRIES,
    infer_instrument_spec,
    required_countries_for_symbols,
)
from app.backend.common.market_calendar import register_dynamic_holidays

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CALENDAR_PARQUET = PROJECT_ROOT / "data" / "historical" / "economic_calendar_4y.parquet"
TV_CALENDAR_URL = "https://economic-calendar.tradingview.com/events"

COUNTRY_TO_CURRENCY: dict[str, str] = {
    "US": "USD",
    "EU": "EUR",
    "DE": "EUR",
    "GB": "GBP",
    "JP": "JPY",
    "CH": "CHF",
    "AU": "AUD",
    "CA": "CAD",
    "NZ": "NZD",
    "TR": "TRY",
    "CN": "CNY",
    "ZA": "ZAR",
    "MX": "MXN",
    "SE": "SEK",
    "NO": "NOK",
    "SG": "SGD",
}

TV_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Origin": "https://www.tradingview.com",
    "Referer": "https://www.tradingview.com/",
}


def get_calendar_path() -> Path:
    env_p = os.getenv("SMC_CALENDAR_PARQUET")
    return Path(env_p) if env_p else DEFAULT_CALENDAR_PARQUET


class EconomicCalendarService:
    """Canlı + 4 yıllık yüksek etkili ekonomik haber kalkanı."""

    def __init__(self, parquet_path: Path | None = None, enabled: bool = True) -> None:
        self.parquet_path = parquet_path or get_calendar_path()
        self.enabled = enabled
        self._events: list[dict[str, Any]] = []
        # Hızlı O(log N) backtest sorgusu için para birimine göre sıralı epoch listeleri
        self._by_ccy_epochs: dict[str, list[float]] = {}
        self._by_ccy_titles: dict[str, list[str]] = {}
        self._last_live_sync: float = 0.0
        self._load_parquet()

    def _rebuild_index(self) -> None:
        by_ccy: dict[str, list[tuple[float, str]]] = {}
        for ev in self._events:
            ccy = ev["currency"]
            by_ccy.setdefault(ccy, []).append((ev["epoch"], ev["title"]))
        self._by_ccy_epochs = {}
        self._by_ccy_titles = {}
        for ccy, pairs in by_ccy.items():
            pairs.sort(key=lambda x: x[0])
            self._by_ccy_epochs[ccy] = [p[0] for p in pairs]
            self._by_ccy_titles[ccy] = [p[1] for p in pairs]

    def _load_parquet(self) -> None:
        if not self.parquet_path.exists():
            return
        try:
            df = pd.read_parquet(self.parquet_path)
            if len(df) == 0:
                return
            self._events = [
                {
                    "id": str(r["id"]),
                    "title": str(r["title"]),
                    "country": str(r["country"]),
                    "currency": str(r["currency"]),
                    "date": r["timestamp"].to_pydatetime().astimezone(timezone.utc).isoformat(),
                    "epoch": float(r["timestamp"].to_pydatetime().astimezone(timezone.utc).timestamp()),
                    "impact": "High",
                }
                for _, r in df.iterrows()
            ]
            self._rebuild_index()
        except Exception as exc:
            logger.debug("Haber takvimi parquet okuma hatası: %s", exc)

    def _save_parquet(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        df = pd.DataFrame(rows)
        df["timestamp"] = pd.to_datetime(df["date"], utc=True)
        df = df.drop_duplicates(subset=["id"]).sort_values("timestamp").reset_index(drop=True)
        self.parquet_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.parquet_path.with_suffix(".parquet.tmp")
        df[["id", "title", "country", "currency", "timestamp"]].to_parquet(tmp, index=False, compression="snappy")
        tmp.replace(self.parquet_path)
        self._load_parquet()

    async def _fetch_range(
        self,
        client: httpx.AsyncClient,
        start_utc: datetime,
        end_utc: datetime,
        countries: str = "US,EU,GB,JP,TR",
        holidays_out: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        try:
            r = await client.get(
                TV_CALENDAR_URL,
                params={
                    "from": start_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                    "to": end_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                    "countries": countries,
                },
            )
            if r.status_code != 200:
                return []
            raw = r.json().get("result") or []
        except Exception as exc:
            logger.debug("TradingView takvim hatası: %s", exc)
            return []

        out: list[dict[str, Any]] = []
        for item in raw:
            dt_str = item.get("date")
            country = str(item.get("country") or "").upper()
            ccy = str(item.get("currency") or COUNTRY_TO_CURRENCY.get(country, "")).upper()
            title = str(item.get("title") or "").strip()
            if not dt_str or not ccy:
                continue
            try:
                dt = datetime.fromisoformat(str(dt_str).replace("Z", "+00:00")).astimezone(timezone.utc)
            except ValueError:
                continue

            # Resmi tatil / banka tatili olaylarını dinamik tatil önbelleğine yakala
            if holidays_out is not None:
                title_lo = title.lower()
                cat_lo = str(item.get("category") or "").lower()
                if "holiday" in title_lo or "holidays" in cat_lo or "bank holiday" in title_lo:
                    holidays_out.append(
                        {
                            "currency": ccy,
                            "country": country,
                            "date": dt.date().isoformat(),
                            "title": title or "Bank Holiday",
                        }
                    )

            # importance == 1 -> High impact
            if item.get("importance") != 1:
                continue
            out.append(
                {
                    "id": str(item.get("id") or f"{country}_{dt.isoformat()}_{title}"),
                    "title": title or "High Impact Event",
                    "country": country,
                    "currency": ccy,
                    "date": dt.isoformat(),
                }
            )
        return out

    def covered_currencies(self) -> set[str]:
        return set(self._by_ccy_epochs.keys())

    def get_missing_currencies(
        self,
        required_currencies: list[str],
        *,
        stale_days: int = 30,
        now_utc: datetime | None = None,
    ) -> list[str]:
        """Parquet arşivinde hiç bulunmayan veya son `stale_days` içinde verisi olmayan para birimleri."""
        now_ep = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).timestamp()
        cutoff_ep = now_ep - stale_days * 86400.0
        missing: list[str] = []
        for raw in required_currencies:
            ccy = "USD" if raw in ("XAU", "XAG", "WTI", "BRENT") else str(raw).strip().upper()
            if not ccy or ccy in missing:
                continue
            epochs = self._by_ccy_epochs.get(ccy)
            if not epochs or epochs[-1] < cutoff_ep:
                missing.append(ccy)
        return missing

    @staticmethod
    def _countries_csv_for_currencies(currencies: list[str]) -> str:
        codes: list[str] = []
        for raw in currencies:
            ccy = "USD" if raw in ("XAU", "XAG", "WTI", "BRENT") else str(raw).strip().upper()
            for c in CURRENCY_TO_COUNTRIES.get(ccy, []):
                if c not in codes:
                    codes.append(c)
        return ",".join(codes) if codes else "US,EU,GB,JP,TR"

    async def sync_if_needed(
        self,
        force: bool = False,
        symbols: list[str] | None = None,
    ) -> int:
        """Canlı kullanım için son 3 gün + önümüzdeki 10 günün yüksek etkili haber + tatillerini senkronlar."""
        if not force and (time.time() - self._last_live_sync) < 3600:
            return len(self._events)
        now = datetime.now(timezone.utc)
        countries = (
            ",".join(required_countries_for_symbols(symbols))
            if symbols
            else "US,EU,GB,JP,CH,AU,CA,NZ,TR"
        )
        holidays_found: list[dict[str, Any]] = []
        async with httpx.AsyncClient(headers=TV_HEADERS, timeout=12.0) as client:
            fetched = await self._fetch_range(
                client,
                now - timedelta(days=3),
                now + timedelta(days=10),
                countries=countries,
                holidays_out=holidays_found,
            )
        if holidays_found:
            await asyncio.to_thread(register_dynamic_holidays, holidays_found)
        if fetched:
            merged = {
                e["id"]: {
                    "id": e["id"],
                    "title": e["title"],
                    "country": e["country"],
                    "currency": e["currency"],
                    "date": e["date"],
                }
                for e in self._events
            }
            for item in fetched:
                merged[item["id"]] = item
            await asyncio.to_thread(self._save_parquet, list(merged.values()))
        self._last_live_sync = time.time()
        return len(self._events)

    async def sync_for_currencies(
        self,
        currencies: list[str],
        *,
        years: int = 4,
        live_only: bool = False,
    ) -> dict[str, Any]:
        """Belirli para birimleri için eksik tarihsel/canlı makro haber + resmi tatil kayıtlarını birleştirir."""
        if not currencies:
            return self.status()
        countries = self._countries_csv_for_currencies(currencies)
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=7) if live_only else (now - timedelta(days=int(years * 365.25) + 15))
        end = now + timedelta(days=14)

        windows: list[tuple[datetime, datetime]] = []
        cursor = start
        while cursor < end:
            nxt = min(end, cursor + timedelta(days=90))
            windows.append((cursor, nxt))
            cursor = nxt + timedelta(seconds=1)

        collected: dict[str, dict[str, Any]] = {
            e["id"]: {
                "id": e["id"],
                "title": e["title"],
                "country": e["country"],
                "currency": e["currency"],
                "date": e["date"],
            }
            for e in self._events
        }
        holidays_found: list[dict[str, Any]] = []

        async with httpx.AsyncClient(headers=TV_HEADERS, timeout=15.0) as client:
            tasks = [
                self._fetch_range(client, w0, w1, countries=countries, holidays_out=holidays_found)
                for w0, w1 in windows
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for res in results:
                if isinstance(res, list):
                    for item in res:
                        collected[item["id"]] = item

        if holidays_found:
            await asyncio.to_thread(register_dynamic_holidays, holidays_found)
        if collected:
            await asyncio.to_thread(self._save_parquet, list(collected.values()))
        self._last_live_sync = time.time()
        return self.status()

    async def sync_historical(
        self,
        years: int = 4,
        symbols: list[str] | None = None,
    ) -> dict[str, Any]:
        """4 yıllık yüksek etkili ekonomik takvim + resmi tatil arşivini 3 aylık dilimler halinde indirir."""
        currencies = (
            list(
                dict.fromkeys(
                    c
                    for s in symbols
                    for c in infer_instrument_spec(s).currencies
                )
            )
            if symbols
            else ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD", "TRY"]
        )
        return await self.sync_for_currencies(currencies, years=years, live_only=False)

    def status(self) -> dict[str, Any]:
        if not self._events:
            return {
                "ready": False,
                "source": "tradingview_calendar",
                "events_count": 0,
                "currencies": [],
                "start_date": None,
                "end_date": None,
                "coverage_years": 0.0,
            }
        start_ep = min(e["epoch"] for e in self._events)
        end_ep = max(e["epoch"] for e in self._events)
        days = max(0.0, (end_ep - start_ep) / 86400.0)
        return {
            "ready": len(self._events) >= 100,
            "source": "tradingview_calendar",
            "events_count": len(self._events),
            "currencies": sorted(self._by_ccy_epochs.keys()),
            "start_date": datetime.fromtimestamp(start_ep, tz=timezone.utc).isoformat(),
            "end_date": datetime.fromtimestamp(end_ep, tz=timezone.utc).isoformat(),
            "coverage_years": round(days / 365.25, 2),
        }

    def upcoming_high_impact(
        self,
        now_utc: datetime,
        hours: int = 48,
        symbol: str | None = None,
    ) -> list[dict[str, Any]]:
        now_ep = now_utc.astimezone(timezone.utc).timestamp()
        start_ep = now_ep - 3600
        end_ep = now_ep + hours * 3600
        allowed_ccy = set(infer_instrument_spec(symbol).currencies) if symbol else None

        out: list[dict[str, Any]] = []
        for ev in self._events:
            if not (start_ep <= ev["epoch"] <= end_ep):
                continue
            if allowed_ccy and ev["currency"] not in allowed_ccy:
                continue
            mins_to = round((ev["epoch"] - now_ep) / 60.0)
            out.append(
                {
                    "title": ev["title"],
                    "country": ev["country"],
                    "currency": ev["currency"],
                    "date": ev["date"],
                    "impact": "High",
                    "minutes_to_event": mins_to,
                }
            )
        return sorted(out, key=lambda x: x["date"])

    def blocks_symbol(
        self,
        symbol: str,
        now_utc: datetime,
        before_min: int = 45,
        after_min: int = 15,
    ) -> tuple[str, str] | None:
        """O(log N) yüksek hızlı haber karartması kontrolü (canlı + 4 yıllık backtest ortak)."""
        if not self.enabled or not self._by_ccy_epochs:
            return None
        spec = infer_instrument_spec(symbol)
        if not spec.currencies:
            return None

        now_ep = now_utc.astimezone(timezone.utc).timestamp()
        # Olay [now - after, now + before] penceresindeyse now karartma içindedir
        lo_ep = now_ep - after_min * 60.0
        hi_ep = now_ep + before_min * 60.0

        for ccy in spec.currencies:
            epochs = self._by_ccy_epochs.get(ccy)
            if not epochs:
                continue
            idx = bisect.bisect_left(epochs, lo_ep)
            if idx < len(epochs) and epochs[idx] <= hi_ep:
                title = self._by_ccy_titles[ccy][idx]
                return ("NEWS_BLACKOUT", f"Yüksek etkili haber: {ccy} {title}")
        return None
