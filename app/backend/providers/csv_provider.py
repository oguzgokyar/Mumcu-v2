"""Yerel CSV veri sağlayıcısı (mevcut EURUSD_15M.csv + data/uploads/*.csv)."""

from __future__ import annotations

import time
from datetime import timezone
from pathlib import Path

import pandas as pd

from app.backend.common.instruments import normalize_symbol
from app.backend.common.types import OHLCVBar, Tick
from app.backend.providers.base import MarketDataProvider

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DATA_DIR = PROJECT_ROOT / "tests" / "test_data" / "EURUSD"
UPLOADS_DIR = PROJECT_ROOT / "data" / "uploads"


class CsvProvider(MarketDataProvider):
    name = "csv"

    def __init__(self, extra_dirs: list[Path] | None = None) -> None:
        self.search_dirs = [UPLOADS_DIR, SAMPLE_DATA_DIR]
        if extra_dirs:
            self.search_dirs = list(extra_dirs) + self.search_dirs

    def list_csv_files(self) -> list[dict[str, str]]:
        files: list[dict[str, str]] = []
        seen: set[str] = set()
        for folder in self.search_dirs:
            if not folder.exists():
                continue
            for p in sorted(folder.glob("*.csv")):
                # Sadece OHLCV dosyalarını al (result_data dosyalarını atla)
                if "result_data" in p.name.lower():
                    continue
                if p.name not in seen:
                    seen.add(p.name)
                    files.append({"name": p.name, "path": str(p)})
        return files

    def resolve_path(self, csv_name: str | None = None, symbol: str = "EURUSD") -> Path | None:
        if csv_name:
            for folder in self.search_dirs:
                candidate = folder / csv_name
                if candidate.exists():
                    return candidate
            direct = Path(csv_name)
            if direct.exists():
                return direct
        norm = normalize_symbol(symbol)
        for item in self.list_csv_files():
            if norm in item["name"].upper():
                return Path(item["path"])
        all_files = self.list_csv_files()
        return Path(all_files[0]["path"]) if all_files else None

    async def fetch_bars(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 1000,
        closed_only: bool = False,
        csv_name: str | None = None,
    ) -> list[OHLCVBar]:
        path = self.resolve_path(csv_name=csv_name, symbol=symbol)
        if path is None or not path.exists():
            return []

        df = pd.read_csv(path)
        cols = {c.lower(): c for c in df.columns}
        date_col = cols.get("date") or cols.get("datetime") or cols.get("time") or cols.get("timestamp")
        if date_col:
            df[date_col] = pd.to_datetime(df[date_col], utc=True, errors="coerce")
            df = df.dropna(subset=[date_col]).sort_values(date_col)
        else:
            return []

        o_col, h_col, l_col, c_col = cols.get("open"), cols.get("high"), cols.get("low"), cols.get("close")
        v_col = cols.get("volume")
        if not all([o_col, h_col, l_col, c_col]):
            return []

        if len(df) > limit:
            df = df.iloc[-limit:]

        norm = normalize_symbol(symbol)
        bars: list[OHLCVBar] = []
        for _, row in df.iterrows():
            ts = row[date_col].to_pydatetime()
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            o, h, l, c = float(row[o_col]), float(row[h_col]), float(row[l_col]), float(row[c_col])
            v = float(row[v_col]) if v_col and pd.notna(row[v_col]) else 0.0
            bars.append(
                OHLCVBar(
                    symbol=norm,
                    timeframe=timeframe,
                    timestamp=ts,
                    open=o,
                    high=max(o, h, l, c),
                    low=min(o, h, l, c),
                    close=c,
                    volume=v,
                    is_open=False,
                )
            )
        return bars

    async def fetch_quote(self, symbol: str) -> Tick | None:
        bars = await self.fetch_bars(symbol, limit=1)
        if not bars:
            return None
        b = bars[-1]
        now_epoch = time.time()
        return Tick(
            symbol=normalize_symbol(symbol),
            bid=b.close,
            ask=b.close,
            mid=b.close,
            source="csv",
            timestamp=b.timestamp,
            epoch=now_epoch,
        )
