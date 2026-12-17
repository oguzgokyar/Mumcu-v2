"""4 Yıllık Güvenli Tarihsel Veri Arşivi (HistData M1 + Yahoo + Biquote Dikişi, Parquet).

- FX / Emtia / Endeks (XAUUSD, EURUSD, GBPUSD, USDJPY, XAGUSD, NAS100...):
  HistData.com M1 ASCII ZIP (geçerli TLS, CAPTCHA yok, Avrupa DST/EET-EEST uyumlu UTC dönüşümü:
  kışın +5 saat, Avrupa yaz saatinde +4 saat)
  + yerel Parquet önbelleği + son güncel günler için Biquote REST birleştirmesi.
  4H ve 1D mumlar için TradingView uyumlu NY Close (17:00 America/New_York) veya UTC hizalama destekler.
- Hisse Senetleri (AAPL, NVDA, THYAO.IS...):
  Yahoo Finance 5 yıllık günlük (1d) ve ~2 yıllık saatlik (1h/4h) arşiv.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import threading
import zipfile
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import AssetClass, OHLCVBar
from app.backend.providers.biquote_rest import BiquoteRestProvider
from app.backend.providers.yahoo_provider import YahooFinanceProvider

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ARCHIVE_DIR = PROJECT_ROOT / "data" / "historical"

HISTDATA_TZ_META_KEY = b"smc_tz_version"
HISTDATA_TZ_VERSION = b"eu_dst_v2"

HISTDATA_BASE_PAGE = "https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes"
HISTDATA_DOWNLOAD_URL = "https://www.histdata.com/get.php"

HISTDATA_SYMBOL_MAP: dict[str, str] = {
    "XAUUSD": "xauusd",
    "XAGUSD": "xagusd",
    "EURUSD": "eurusd",
    "GBPUSD": "gbpusd",
    "USDJPY": "usdjpy",
    "USDCHF": "usdchf",
    "AUDUSD": "audusd",
    "USDCAD": "usdcad",
    "NZDUSD": "nzdusd",
    "EURGBP": "eurgbp",
    "EURJPY": "eurjpy",
    "GBPJPY": "gbpjpy",
    "AUDJPY": "audjpy",
    "AUDCAD": "audcad",
    "AUDCHF": "audchf",
    "AUDNZD": "audnzd",
    "CADJPY": "cadjpy",
    "CADCHF": "cadchf",
    "CHFJPY": "chfjpy",
    "EURAUD": "euraud",
    "EURCAD": "eurcad",
    "EURCHF": "eurchf",
    "EURNZD": "eurnzd",
    "GBPAUD": "gbpaud",
    "GBPCAD": "gbpcad",
    "GBPCHF": "gbpchf",
    "GBPNZD": "gbpnzd",
    "NZDCAD": "nzdcad",
    "NZDCHF": "nzdchf",
    "NZDJPY": "nzdjpy",
    "NAS100": "nsxusd",
    "USTEC": "nsxusd",
    "US100": "nsxusd",
    "SPX500": "spxusd",
    "US500": "spxusd",
    "US30": "udousd",
    "DE40": "grxeur",
    "GER40": "grxeur",
    "DAX": "grxeur",
    "UK100": "ukxgbp",
    "WTI": "wtiusd",
    "USOIL": "wtiusd",
    "BRENT": "bcousd",
}

RESAMPLE_RULE_MAP: dict[str, str] = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "1h",
    "4h": "4h",
    "1d": "1D",
}

_TF_SECONDS_ARCHIVE: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}


def _df_to_ohlcv_bars(df: pd.DataFrame, symbol: str, tf: str) -> list[OHLCVBar]:
    if len(df) == 0:
        return []
    return [
        OHLCVBar(
            symbol=symbol,
            timeframe=tf,
            timestamp=ts.to_pydatetime(),
            open=float(o),
            high=float(h),
            low=float(l),
            close=float(c),
            volume=float(v),
            is_open=False,
        )
        for ts, o, h, l, c, v in zip(
            df["timestamp"], df["open"], df["high"], df["low"], df["close"], df["volume"]
        )
    ]


def _file_time_bounds_utc(filename: str) -> tuple[datetime, datetime] | None:
    """m1_YYYY_MM.parquet veya m1_YYYY.parquet dosya adından UTC kapsama aralığını döndürür."""
    m_ym = re.match(r"^m1_(\d{4})_(\d{2})\.parquet$", filename)
    if m_ym:
        y, mo = int(m_ym.group(1)), int(m_ym.group(2))
        if 1 <= mo <= 12:
            start = datetime(y, mo, 1, tzinfo=timezone.utc)
            end = datetime(y + 1, 1, 1, tzinfo=timezone.utc) if mo == 12 else datetime(y, mo + 1, 1, tzinfo=timezone.utc)
            return start, end
    m_y = re.match(r"^m1_(\d{4})\.parquet$", filename)
    if m_y:
        y = int(m_y.group(1))
        return datetime(y, 1, 1, tzinfo=timezone.utc), datetime(y + 1, 1, 1, tzinfo=timezone.utc)
    return None


def get_archive_root() -> Path:
    env_dir = os.getenv("SMC_HISTORICAL_DIR")
    return Path(env_dir) if env_dir else DEFAULT_ARCHIVE_DIR


def _last_sunday_of_month(year: int, month: int) -> datetime:
    """Verilen yıl/ayın son Pazar gününü 00:00 UTC olarak döndürür."""
    if month == 12:
        nxt = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        nxt = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    last_day = nxt - timedelta(days=1)
    offset = (last_day.weekday() + 1) % 7  # Pazar=6 -> 0, Pzt=0 -> 1 ...
    return last_day - timedelta(days=offset)


def eu_dst_bounds_utc(year: int) -> tuple[datetime, datetime]:
    """Avrupa Yaz Saati (EET/EEST) sınırları: Mart son Pazar 01:00 UTC -> Ekim son Pazar 01:00 UTC."""
    start = _last_sunday_of_month(year, 3).replace(hour=1, minute=0, second=0, microsecond=0)
    end = _last_sunday_of_month(year, 10).replace(hour=1, minute=0, second=0, microsecond=0)
    return start, end


def apply_eu_dst_fix_to_plus5_utc(ts_plus5: pd.Series) -> pd.Series:
    """
    HistData ham saatleri EET/EEST (UTC+2/UTC+3) sunucusundan sabit -7h alınarak üretildiği için
    kışın UTC-5 (+5h gerekir), Avrupa yaz saatinde UTC-4 (+4h gerekir) olur.
    Halihazırda +5h eklenmiş UTC serisinde Avrupa DST dönemine düşen kayıtları -1 saat düzeltir.
    """
    if len(ts_plus5) == 0:
        return ts_plus5
    s = ts_plus5
    if s.dt.tz is None:
        s = s.dt.tz_localize("UTC")
    else:
        s = s.dt.tz_convert("UTC")

    mask = pd.Series(False, index=s.index)
    years = s.dt.year.dropna().unique()
    for y_raw in years:
        y = int(y_raw)
        start_utc, end_utc = eu_dst_bounds_utc(y)
        # +5h uygulanmış seride Mart son Pazar 02:00 UTC <= ts < Ekim son Pazar 02:00 UTC yaz dönemidir
        lo = pd.Timestamp(start_utc + timedelta(hours=1))
        hi = pd.Timestamp(end_utc + timedelta(hours=1))
        mask |= (s >= lo) & (s < hi)

    if mask.any():
        s = s.where(~mask, s - pd.Timedelta(hours=1))
    return s


def write_histdata_parquet(df: pd.DataFrame, dest: Path) -> None:
    """HistData Parquet dosyasını tz sürüm metadata'sıyla atomik olarak yazar."""
    table = pa.Table.from_pandas(df, preserve_index=False)
    existing_meta = dict(table.schema.metadata or {})
    existing_meta[HISTDATA_TZ_META_KEY] = HISTDATA_TZ_VERSION
    table = table.replace_schema_metadata(existing_meta)
    tmp = dest.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp, compression="snappy")
    tmp.replace(dest)


def read_parquet_tz_version(path: Path) -> str | None:
    """Parquet dosya şemasındaki smc_tz_version bilgisini okur."""
    try:
        schema = pq.read_schema(path)
        meta = schema.metadata or {}
        raw = meta.get(HISTDATA_TZ_META_KEY)
        return raw.decode("utf-8") if raw is not None else None
    except Exception:
        return None


def migrate_legacy_parquet_file(path: Path) -> bool:
    """
    Eski (sabit +5h) HistData M1 Parquet dosyasını tek seferlik ve idempotent olarak
    Avrupa DST uyumlu UTC (eu_dst_v2) biçimine geçirir. Zaten güncel ise False döndürür.
    """
    if read_parquet_tz_version(path) == HISTDATA_TZ_VERSION.decode("utf-8"):
        return False
    df = pd.read_parquet(path)
    if len(df) == 0 or "timestamp" not in df.columns:
        write_histdata_parquet(df, path)
        return True
    df["timestamp"] = apply_eu_dst_fix_to_plus5_utc(df["timestamp"])
    df = df.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp").reset_index(drop=True)
    write_histdata_parquet(df, path)
    return True


def migrate_all_legacy_histdata_parquets(root_dir: Path | None = None) -> dict[str, int]:
    """Kök arşiv klasöründeki tüm eski m1_*.parquet dosyalarını güvenli şekilde migrate eder."""
    base = root_dir or get_archive_root()
    migrated = 0
    skipped = 0
    if not base.exists():
        return {"migrated": 0, "skipped": 0}
    for fp in sorted(base.rglob("m1_*.parquet")):
        if migrate_legacy_parquet_file(fp):
            migrated += 1
        else:
            skipped += 1
    return {"migrated": migrated, "skipped": skipped}


def parse_histdata_csv_bytes(raw_bytes: bytes) -> tuple[pd.DataFrame, dict[str, int]]:
    """
    HistData ASCII M1 CSV içeriğini gerçek UTC zaman damgalı temiz DataFrame'e çevirir.
    Format: YYYYMMDD HHMMSS;open;high;low;close;volume
    Not: HistData verisi kışın UTC-5 (+5h), Avrupa yaz saati (EEST) döneminde UTC-4 (+4h) gelir.
    """
    df = pd.read_csv(
        io.BytesIO(raw_bytes),
        sep=";",
        header=None,
        names=["dt_str", "open", "high", "low", "close", "volume"],
        dtype={"dt_str": str, "open": float, "high": float, "low": float, "close": float, "volume": float},
        on_bad_lines="skip",
    )
    raw_count = len(df)
    if raw_count == 0:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"]), {
            "raw": 0,
            "invalid": 0,
            "duplicates": 0,
        }

    # Önce +5 saat (kış EST -> UTC), ardından Avrupa DST dönemi için -1 saat (yaz +4h -> gerçek UTC)
    ts = pd.to_datetime(df["dt_str"], format="%Y%m%d %H%M%S", errors="coerce")
    valid_ts = ts.notna()
    df = df.loc[valid_ts].copy()
    ts_plus5 = (ts.loc[valid_ts] + pd.Timedelta(hours=5)).dt.tz_localize("UTC")
    df["timestamp"] = apply_eu_dst_fix_to_plus5_utc(ts_plus5)
    df = df.dropna(subset=["timestamp", "open", "high", "low", "close"])

    # Pozitif fiyat ve OHLC tutarlılığı
    valid_mask = (df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0)
    df = df.loc[valid_mask].copy()
    df["high"] = df[["open", "high", "low", "close"]].max(axis=1)
    df["low"] = df[["open", "high", "low", "close"]].min(axis=1)
    invalid_dropped = raw_count - len(df)

    before_dedup = len(df)
    df = df.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp")
    duplicates_removed = before_dedup - len(df)

    out = df[["timestamp", "open", "high", "low", "close", "volume"]].reset_index(drop=True)
    return out, {
        "raw": raw_count,
        "invalid": int(invalid_dropped),
        "duplicates": int(duplicates_removed),
    }


class HistoricalArchiveStore:
    def __init__(
        self,
        root_dir: Path | None = None,
        biquote_rest: BiquoteRestProvider | None = None,
        yahoo: YahooFinanceProvider | None = None,
    ) -> None:
        self.root_dir = root_dir or get_archive_root()
        self.biquote_rest = biquote_rest or BiquoteRestProvider()
        self.yahoo = yahoo or YahooFinanceProvider()
        self.sync_progress: dict[str, dict[str, Any]] = {}
        self._sync_locks: dict[str, asyncio.Lock] = {}
        self._cache_lock = threading.Lock()
        self._status_cache: dict[str, tuple[tuple[tuple[str, int, int], ...], dict[str, Any]]] = {}
        self._tail_cache: OrderedDict[
            tuple[str, str, int, str, tuple[tuple[str, int, int], ...]], list[OHLCVBar]
        ] = OrderedDict()
        self._tail_cache_max = 64

    def _archive_signature(self, sym_dir: Path) -> tuple[tuple[str, int, int], ...]:
        if not sym_dir.exists():
            return ()
        entries: list[tuple[str, int, int]] = []
        for pattern in ("m1_*.parquet", "yahoo_*.parquet"):
            for fp in sym_dir.glob(pattern):
                try:
                    st = fp.stat()
                    entries.append((fp.name, st.st_size, st.st_mtime_ns))
                except OSError:
                    continue
        entries.sort()
        return tuple(entries)

    def invalidate_cache(self, symbol: str | None = None) -> None:
        with self._cache_lock:
            if symbol is None:
                self._status_cache.clear()
                self._tail_cache.clear()
            else:
                norm = normalize_symbol(symbol)
                self._status_cache.pop(norm, None)
                stale_keys = [k for k in self._tail_cache if k[0] == norm]
                for k in stale_keys:
                    self._tail_cache.pop(k, None)

    def _lock_for(self, symbol: str) -> asyncio.Lock:
        norm = normalize_symbol(symbol)
        if norm not in self._sync_locks:
            self._sync_locks[norm] = asyncio.Lock()
        return self._sync_locks[norm]

    def _sym_dir(self, symbol: str) -> Path:
        return self.root_dir / normalize_symbol(symbol)

    @staticmethod
    def histdata_slug(symbol: str) -> str | None:
        norm = normalize_symbol(symbol)
        if norm in HISTDATA_SYMBOL_MAP:
            return HISTDATA_SYMBOL_MAP[norm]
        spec = infer_instrument_spec(norm)
        if spec.asset_class == AssetClass.FOREX and len(norm) == 6 and norm.isalpha():
            return norm.lower()
        return None

    def get_status(self, symbol: str) -> dict[str, Any]:
        norm = normalize_symbol(symbol)
        spec = infer_instrument_spec(norm)
        sym_dir = self._sym_dir(norm)
        slug = self.histdata_slug(norm)
        sig = self._archive_signature(sym_dir)

        with self._cache_lock:
            cached = self._status_cache.get(norm)
            if cached is not None and cached[0] == sig:
                out = dict(cached[1])
                out["syncing"] = self.sync_progress.get(norm, {}).get("status") == "running"
                out["progress"] = self.sync_progress.get(norm)
                return out

        m1_files = sorted(sym_dir.glob("m1_*.parquet")) if sym_dir.exists() else []
        stock_files = sorted(sym_dir.glob("yahoo_*.parquet")) if sym_dir.exists() else []

        if m1_files:
            start_ts = None
            end_ts = None
            total_rows = 0
            total_bytes = 0
            for fp in m1_files:
                total_bytes += fp.stat().st_size
                try:
                    part = pd.read_parquet(fp, columns=["timestamp"])
                    if len(part) > 0:
                        total_rows += len(part)
                        s0 = part["timestamp"].iloc[0]
                        s1 = part["timestamp"].iloc[-1]
                        if start_ts is None or s0 < start_ts:
                            start_ts = s0
                        if end_ts is None or s1 > end_ts:
                            end_ts = s1
                except Exception:
                    continue
            days = (end_ts - start_ts).days if (start_ts is not None and end_ts is not None) else 0
            base_status = {
                "symbol": norm,
                "asset_class": spec.asset_class.value,
                "source": "histdata_m1",
                "supported_4y": True,
                "ready": days >= 300,
                "files_count": len(m1_files),
                "bars_m1": total_rows,
                "size_mb": round(total_bytes / (1024 * 1024), 2),
                "start_date": start_ts.isoformat() if start_ts is not None else None,
                "end_date": end_ts.isoformat() if end_ts is not None else None,
                "coverage_years": round(days / 365.25, 2) if days > 0 else 0.0,
            }
        elif stock_files:
            # Hisse arşivi özeti
            daily_fp = sym_dir / "yahoo_1d.parquet"
            start_ts = None
            end_ts = None
            rows = 0
            total_bytes = sum(f.stat().st_size for f in stock_files)
            if daily_fp.exists():
                part = pd.read_parquet(daily_fp, columns=["timestamp"])
                if len(part) > 0:
                    rows = len(part)
                    start_ts = part["timestamp"].iloc[0]
                    end_ts = part["timestamp"].iloc[-1]
            days = (end_ts - start_ts).days if (start_ts is not None and end_ts is not None) else 0
            base_status = {
                "symbol": norm,
                "asset_class": spec.asset_class.value,
                "source": "yahoo_archive",
                "supported_4y": True,
                "ready": rows >= 200,
                "files_count": len(stock_files),
                "bars_m1": rows,
                "size_mb": round(total_bytes / (1024 * 1024), 2),
                "start_date": start_ts.isoformat() if start_ts is not None else None,
                "end_date": end_ts.isoformat() if end_ts is not None else None,
                "coverage_years": round(days / 365.25, 2) if days > 0 else 0.0,
            }
        else:
            base_status = {
                "symbol": norm,
                "asset_class": spec.asset_class.value,
                "source": "histdata_m1" if slug else "yahoo_archive",
                "supported_4y": True,
                "ready": False,
                "files_count": 0,
                "bars_m1": 0,
                "size_mb": 0.0,
                "start_date": None,
                "end_date": None,
                "coverage_years": 0.0,
            }

        with self._cache_lock:
            self._status_cache[norm] = (sig, base_status)

        return {
            **base_status,
            "syncing": self.sync_progress.get(norm, {}).get("status") == "running",
            "progress": self.sync_progress.get(norm),
        }

    def inspect_missing_coverage(
        self,
        symbol: str,
        *,
        years: int = 4,
        stale_days: int = 3,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Sembolün yerel arşivinde eksik olan yıl/ay dilimlerini ve bayatlık durumunu tespit eder."""
        norm = normalize_symbol(symbol)
        now = now_utc or datetime.now(timezone.utc)
        sym_dir = self._sym_dir(norm)
        slug = self.histdata_slug(norm)
        st = self.get_status(norm)

        if slug:
            start_year = now.year - years
            missing_chunks: list[str] = []
            for y in range(start_year, now.year):
                if not (sym_dir / f"m1_{y}.parquet").exists():
                    missing_chunks.append(str(y))
            for m in range(1, now.month + 1):
                fp = sym_dir / f"m1_{now.year}_{m:02d}.parquet"
                if not fp.exists():
                    missing_chunks.append(f"{now.year}-{m:02d}")
            # Son bar tarihinin bayatlığı
            end_iso = st.get("end_date")
            stale = False
            days_behind: int | None = None
            if end_iso:
                try:
                    end_dt = datetime.fromisoformat(str(end_iso)).astimezone(timezone.utc)
                    days_behind = max(0, (now - end_dt).days)
                    stale = days_behind > stale_days
                except ValueError:
                    stale = True
            else:
                stale = True
            return {
                "symbol": norm,
                "source": "histdata_m1",
                "ready": bool(st["ready"]),
                "missing_chunks": missing_chunks,
                "missing_count": len(missing_chunks),
                "days_behind": days_behind,
                "stale": stale,
                "needs_sync": (len(missing_chunks) > 0) or stale or (not st["ready"]),
            }

        # Yahoo hisse / desteklenmeyen enstrüman arşivi
        missing_files: list[str] = []
        for fname in ("yahoo_1d.parquet", "yahoo_1h.parquet"):
            if not (sym_dir / fname).exists():
                missing_files.append(fname)
        end_iso = st.get("end_date")
        days_behind = None
        stale = False
        if end_iso:
            try:
                end_dt = datetime.fromisoformat(str(end_iso)).astimezone(timezone.utc)
                days_behind = max(0, (now - end_dt).days)
                stale = days_behind > stale_days
            except ValueError:
                stale = True
        else:
            stale = True
        return {
            "symbol": norm,
            "source": "yahoo_archive",
            "ready": bool(st["ready"]),
            "missing_chunks": missing_files,
            "missing_count": len(missing_files),
            "days_behind": days_behind,
            "stale": stale,
            "needs_sync": (len(missing_files) > 0) or stale or (not st["ready"]),
        }

    async def sync_missing(
        self,
        symbol: str,
        *,
        years: int = 4,
        stale_days: int = 3,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """
        Yalnızca eksik yıl/ay dosyalarını (ve bayatsa güncel ayı) indirir;
        mevcut sağlam geçmiş arşiv dosyalarını tekrar indirmez.
        """
        norm = normalize_symbol(symbol)
        now = now_utc or datetime.now(timezone.utc)
        cov = self.inspect_missing_coverage(norm, years=years, stale_days=stale_days, now_utc=now)
        if not cov["needs_sync"]:
            return self.get_status(norm)

        slug = self.histdata_slug(norm)
        if slug:
            # Güncel ay dosyası mevcut ama bayatsa sadece güncel ayı yenilemeye zorla
            cur_month_fp = self._sym_dir(norm) / f"m1_{now.year}_{now.month:02d}.parquet"
            if cov["stale"] and cur_month_fp.exists():
                try:
                    cur_month_fp.unlink()
                except OSError:
                    pass
            return await self.sync_symbol(norm, years=years, force=False, now_utc=now)

        return await self.sync_symbol(norm, years=years, force=cov["stale"], now_utc=now)

    async def _download_histdata_chunk(
        self,
        client: httpx.AsyncClient,
        slug: str,
        year: int,
        month: int | None = None,
    ) -> pd.DataFrame | None:
        if month is None:
            page_url = f"{HISTDATA_BASE_PAGE}/{slug}/{year}"
            datemonth = f"{year}"
        else:
            page_url = f"{HISTDATA_BASE_PAGE}/{slug}/{year}/{month:02d}"
            datemonth = f"{year}{month:02d}"

        try:
            page = await client.get(page_url)
            if page.status_code != 200:
                return None
            tk_m = re.search(r'id="tk"[^>]*value="([^"]+)"', page.text) or re.search(
                r'name="tk"[^>]*value="([^"]+)"', page.text
            )
            if not tk_m:
                return None

            dl = await client.post(
                HISTDATA_DOWNLOAD_URL,
                data={
                    "tk": tk_m.group(1),
                    "date": str(year),
                    "datemonth": datemonth,
                    "platform": "ASCII",
                    "timeframe": "M1",
                    "fxpair": slug.upper(),
                },
                headers={"Referer": page_url},
            )
            if dl.status_code != 200 or dl.content[:2] != b"PK":
                return None

            with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
                csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if not csv_names:
                    return None
                raw_csv = zf.read(csv_names[0])

            df, _ = await asyncio.to_thread(parse_histdata_csv_bytes, raw_csv)
            return df if len(df) > 0 else None
        except Exception as exc:
            logger.debug("HistData indirme atlandı (%s %s): %s", slug, datemonth, exc)
            return None

    async def sync_symbol(
        self,
        symbol: str,
        years: int = 4,
        force: bool = False,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Sembol için 4 yıllık tarihsel arşivi yerel Parquet olarak indirir/günceller."""
        norm = normalize_symbol(symbol)
        async with self._lock_for(norm):
            now = now_utc or datetime.now(timezone.utc)
            sym_dir = self._sym_dir(norm)
            sym_dir.mkdir(parents=True, exist_ok=True)
            slug = self.histdata_slug(norm)

            if slug:
                res = await self._sync_histdata(norm, slug, years, force, now, sym_dir)
            else:
                res = await self._sync_yahoo_stock(norm, years, force, sym_dir)
            self.invalidate_cache(norm)
            return res

    async def _sync_histdata(
        self,
        norm: str,
        slug: str,
        years: int,
        force: bool,
        now: datetime,
        sym_dir: Path,
    ) -> dict[str, Any]:
        start_year = now.year - years
        # Tamamlanmış geçmiş yıllar (örn. 2022, 2023, 2024, 2025)
        targets: list[tuple[int, int | None, Path]] = []
        for y in range(start_year, now.year):
            targets.append((y, None, sym_dir / f"m1_{y}.parquet"))
        # İçinde bulunduğumuz yılın ayları (1 .. mevcut ay)
        for m in range(1, now.month + 1):
            targets.append((now.year, m, sym_dir / f"m1_{now.year}_{m:02d}.parquet"))

        pending = [t for t in targets if force or not t[2].exists()]
        total = len(pending)
        self.sync_progress[norm] = {
            "status": "running",
            "completed": 0,
            "total": total,
            "current": "",
            "started_at": now.isoformat(),
        }

        if total > 0:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            async with httpx.AsyncClient(headers=headers, timeout=30.0, follow_redirects=True) as client:
                done = 0
                for y, m, dest in pending:
                    label = f"{y}" if m is None else f"{y}-{m:02d}"
                    self.sync_progress[norm]["current"] = label
                    df = await self._download_histdata_chunk(client, slug, y, m)
                    if df is not None and len(df) > 0:
                        await asyncio.to_thread(write_histdata_parquet, df, dest)
                    done += 1
                    self.sync_progress[norm]["completed"] = done

        self.sync_progress[norm]["status"] = "done"
        self.sync_progress[norm]["finished_at"] = datetime.now(timezone.utc).isoformat()
        return self.get_status(norm)

    async def _sync_yahoo_stock(
        self,
        norm: str,
        years: int,
        force: bool,
        sym_dir: Path,
    ) -> dict[str, Any]:
        self.sync_progress[norm] = {
            "status": "running",
            "completed": 0,
            "total": 2,
            "current": "1d (5Y)",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        ticker = self.yahoo.to_yahoo_ticker(norm)
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

        async with httpx.AsyncClient(headers=headers, timeout=20.0) as client:
            for idx, (tf, y_int, y_range, fname) in enumerate(
                [
                    ("1d", "1d", f"{max(years + 1, 5)}y", "yahoo_1d.parquet"),
                    ("1h", "60m", "730d", "yahoo_1h.parquet"),
                ]
            ):
                dest = sym_dir / fname
                self.sync_progress[norm]["current"] = f"{tf} ({y_range})"
                if force or not dest.exists() or (datetime.now().timestamp() - dest.stat().st_mtime) > 43200:
                    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
                    try:
                        r = await client.get(url, params={"interval": y_int, "range": y_range})
                        if r.status_code == 200:
                            df = _parse_yahoo_json_to_df(r.json())
                            if len(df) > 0:
                                tmp = dest.with_suffix(".parquet.tmp")
                                await asyncio.to_thread(df.to_parquet, tmp, index=False, compression="snappy")
                                tmp.replace(dest)
                    except Exception as exc:
                        logger.debug("Yahoo arşiv hatası (%s %s): %s", norm, tf, exc)
                self.sync_progress[norm]["completed"] = idx + 1

        self.sync_progress[norm]["status"] = "done"
        return self.get_status(norm)

    async def load_bars(
        self,
        symbol: str,
        timeframe: str = "1h",
        years: int = 4,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        auto_sync: bool = True,
        stitch_live: bool = True,
        session_align: Literal["ny_close", "utc"] = "ny_close",
    ) -> tuple[list[OHLCVBar], dict[str, Any]]:
        """
        Yerel 4 yıllık Parquet arşivinden istenen TF ve tarih aralığında mumları döndürür.
        Arşiv yoksa ve auto_sync=True ise otomatik indirir.
        session_align:
          - "ny_close": TradingView Forex/Emtia standardı (17:00 America/New_York gün kapanışı, Pazar cüce mumu yok).
          - "utc": 00:00 UTC hizalı standart gruplama.
        """
        norm = normalize_symbol(symbol)
        tf = timeframe.lower()
        now = datetime.now(timezone.utc)
        end_dt = end_date.astimezone(timezone.utc) if end_date else now
        start_dt = start_date.astimezone(timezone.utc) if start_date else (end_dt - timedelta(days=int(years * 365.25)))

        status = await asyncio.to_thread(self.get_status, norm)
        if not status["ready"] and auto_sync:
            await self.sync_symbol(norm, years=max(years, 4))
            status = await asyncio.to_thread(self.get_status, norm)

        sym_dir = self._sym_dir(norm)
        slug = self.histdata_slug(norm)
        stitch_gap_hours = 0.0
        price_basis = "BID (HistData)"

        if slug:
            df = await asyncio.to_thread(
                self._load_and_resample_m1, sym_dir, tf, start_dt, end_dt, session_align
            )
            source_label = "histdata_4y"
            # Eksik son günleri Biquote REST ile dikişle
            if stitch_live and end_dt >= (now - timedelta(days=35)):
                if session_align == "ny_close" and tf in ("4h", "1d"):
                    # NY Close modunda 4h/1d dikişini Biquote 1h'den aynı NY Close sınırıyla üret
                    live_1h = await self.biquote_rest.fetch_bars(norm, timeframe="1h", limit=500, closed_only=True)
                    if live_1h:
                        raw_live_df = pd.DataFrame(
                            {
                                "timestamp": [b.timestamp for b in live_1h],
                                "open": [b.open for b in live_1h],
                                "high": [b.high for b in live_1h],
                                "low": [b.low for b in live_1h],
                                "close": [b.close for b in live_1h],
                                "volume": [b.volume for b in live_1h],
                            }
                        )
                        live_df = _resample_ohlc_df(raw_live_df, tf, session_align="ny_close", synthetic_vol=False)
                    else:
                        live_df = pd.DataFrame()
                else:
                    live_bars = await self.biquote_rest.fetch_bars(norm, timeframe=tf, limit=500, closed_only=True)
                    live_df = (
                        pd.DataFrame(
                            {
                                "timestamp": [b.timestamp for b in live_bars],
                                "open": [b.open for b in live_bars],
                                "high": [b.high for b in live_bars],
                                "low": [b.low for b in live_bars],
                                "close": [b.close for b in live_bars],
                                "volume": [b.volume for b in live_bars],
                            }
                        )
                        if live_bars
                        else pd.DataFrame()
                    )

                if len(live_df) > 0:
                    if len(df) > 0:
                        last_arch_ts = df["timestamp"].iloc[-1]
                        tail = live_df[live_df["timestamp"] > last_arch_ts]
                        if len(tail) > 0:
                            gap_sec = (tail["timestamp"].iloc[0] - last_arch_ts).total_seconds()
                            stitch_gap_hours = round(max(0.0, gap_sec / 3600.0), 1)
                            df = pd.concat([df, tail], ignore_index=True)
                            source_label = "histdata_4y+biquote"
                            price_basis = "BID (HistData) + MID (ScoreCM)"
                    else:
                        df = live_df
                        source_label = "biquote"
                        price_basis = "MID (ScoreCM)"
        else:
            df = await asyncio.to_thread(self._load_yahoo_archive, sym_dir, tf, start_dt, end_dt)
            source_label = "yahoo_archive"
            price_basis = "LAST (Yahoo)"

        if len(df) > 0:
            df = df[(df["timestamp"] >= start_dt) & (df["timestamp"] <= end_dt)].reset_index(drop=True)

        bars: list[OHLCVBar] = await asyncio.to_thread(_df_to_ohlcv_bars, df, norm, tf) if len(df) > 0 else []

        # Hafta sonu (~52 saat) üzerindeki boşlukları kullanıcıya şeffaf olarak raporla
        gap_days = round(stitch_gap_hours / 24.0, 1) if stitch_gap_hours > 72.0 else 0.0
        gap_warning = (
            f"Arşiv ile canlı Biquote dikişi arasında {gap_days} gün eksik veri boşluğu var; "
            "'Eksik Ayları Güncelle' ile kapatabilirsiniz."
            if gap_days > 0
            else None
        )

        meta = {
            "source": source_label,
            "price_basis": price_basis,
            "candle_align": session_align if (slug and tf in ("4h", "1d")) else "utc",
            "stitch_gap_hours": stitch_gap_hours,
            "stitch_gap_days": gap_days,
            "gap_warning": gap_warning,
            "archive_status": status,
            "start_date": bars[0].timestamp.isoformat() if bars else None,
            "end_date": bars[-1].timestamp.isoformat() if bars else None,
            "bars_count": len(bars),
        }
        return bars, meta

    async def load_recent_bars(
        self,
        symbol: str,
        timeframe: str = "15m",
        count: int = 300,
        session_align: Literal["ny_close", "utc"] = "ny_close",
    ) -> list[OHLCVBar]:
        """
        Canlı grafik backfill ve MTF HTF tamamlaması için arşivdeki son `count` mumu
        dar takvim penceresi + dosya imzası bazlı RAM LRU önbelleğiyle (event-loop bloklamadan) döndürür.
        """
        norm = normalize_symbol(symbol)
        tf = timeframe.lower()
        target = max(1, int(count))
        sym_dir = self._sym_dir(norm)
        sig = self._archive_signature(sym_dir)
        if not sig:
            return []

        cache_key = (norm, tf, target, session_align, sig)
        with self._cache_lock:
            cached = self._tail_cache.get(cache_key)
            if cached is not None:
                self._tail_cache.move_to_end(cache_key)
                return list(cached)

        status = await asyncio.to_thread(self.get_status, norm)
        if not status["ready"]:
            return []

        now = datetime.now(timezone.utc)
        anchor_end = now
        end_iso = status.get("end_date")
        if end_iso:
            try:
                parsed_end = datetime.fromisoformat(str(end_iso)).astimezone(timezone.utc)
                anchor_end = min(now, parsed_end + timedelta(days=1))
            except ValueError:
                anchor_end = now

        spec = infer_instrument_spec(norm)
        tf_sec = _TF_SECONDS_ARCHIVE.get(tf, 900)
        cal_mult = 6 if (spec.asset_class == AssetClass.STOCK and tf_sec <= 14400) else 2
        pad_days = 14 if tf_sec <= 14400 else 30
        start_dt = anchor_end - timedelta(seconds=tf_sec * target * cal_mult) - timedelta(days=pad_days)
        slug = self.histdata_slug(norm)

        def _load_tail_sync(q_start: datetime) -> list[OHLCVBar]:
            if slug:
                df = self._load_and_resample_m1(sym_dir, tf, q_start, anchor_end, session_align)
            else:
                df = self._load_yahoo_archive(sym_dir, tf, q_start, anchor_end)
            if len(df) == 0:
                return []
            df = df[(df["timestamp"] >= q_start) & (df["timestamp"] <= anchor_end)]
            if len(df) > target:
                df = df.iloc[-target:]
            return _df_to_ohlcv_bars(df.reset_index(drop=True), norm, tf)

        bars = await asyncio.to_thread(_load_tail_sync, start_dt)
        if len(bars) < target:
            # Uzun tatil/seans boşluğu varsa pencereyi 2x genişletip son bir kez dene
            wider_start = anchor_end - timedelta(seconds=tf_sec * target * cal_mult * 2) - timedelta(days=pad_days * 2)
            wider_bars = await asyncio.to_thread(_load_tail_sync, wider_start)
            if len(wider_bars) > len(bars):
                bars = wider_bars[-target:]

        with self._cache_lock:
            self._tail_cache[cache_key] = list(bars)
            self._tail_cache.move_to_end(cache_key)
            while len(self._tail_cache) > self._tail_cache_max:
                self._tail_cache.popitem(last=False)

        return bars

    def _load_and_resample_m1(
        self,
        sym_dir: Path,
        tf: str,
        start_dt: datetime,
        end_dt: datetime,
        session_align: Literal["ny_close", "utc"] = "ny_close",
    ) -> pd.DataFrame:
        files = sorted(sym_dir.glob("m1_*.parquet"))
        if not files:
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

        # Yalnızca [start_dt - 7gün, end_dt] aralığıyla kesişen yıllık/aylık dosyaları oku
        lo_dt = start_dt - timedelta(days=7)
        hi_dt = end_dt
        needed_years = set(range(lo_dt.year, hi_dt.year + 1))
        parts: list[pd.DataFrame] = []
        for fp in files:
            bounds = _file_time_bounds_utc(fp.name)
            if bounds is not None:
                f_start, f_end = bounds
                if f_end < lo_dt or f_start > hi_dt:
                    continue
            else:
                m = re.search(r"m1_(\d{4})", fp.name)
                if m and int(m.group(1)) not in needed_years:
                    continue
            try:
                parts.append(pd.read_parquet(fp))
            except Exception:
                continue

        if not parts:
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

        df = pd.concat(parts, ignore_index=True)
        df = df.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp")
        df = df[(df["timestamp"] >= start_dt - timedelta(days=7)) & (df["timestamp"] <= end_dt)]

        if tf == "1m" or len(df) == 0:
            return df.reset_index(drop=True)

        return _resample_ohlc_df(df, tf, session_align=session_align, synthetic_vol=True)

    def _load_yahoo_archive(
        self,
        sym_dir: Path,
        tf: str,
        start_dt: datetime,
        end_dt: datetime,
    ) -> pd.DataFrame:
        if tf == "1d":
            fp = sym_dir / "yahoo_1d.parquet"
            if not fp.exists():
                return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
            df = pd.read_parquet(fp)
            return df[(df["timestamp"] >= start_dt) & (df["timestamp"] <= end_dt)].reset_index(drop=True)

        fp = sym_dir / "yahoo_1h.parquet"
        if not fp.exists():
            fp = sym_dir / "yahoo_1d.parquet"
        if not fp.exists():
            return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

        df = pd.read_parquet(fp)
        df = df[(df["timestamp"] >= start_dt) & (df["timestamp"] <= end_dt)]
        if tf == "4h" and len(df) > 0:
            df = (
                df.set_index("timestamp")
                .resample("4h", label="left", closed="left")
                .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                .dropna(subset=["open", "high", "low", "close"])
                .reset_index()
            )
        return df.reset_index(drop=True)


def _resample_ohlc_df(
    df: pd.DataFrame,
    tf: str,
    session_align: Literal["ny_close", "utc"] = "ny_close",
    synthetic_vol: bool = True,
) -> pd.DataFrame:
    """
    UTC zaman damgalı OHLCV DataFrame'ini hedef TF'e resample eder.
    - session_align="ny_close" ve tf in ("4h", "1d"):
      17:00 America/New_York (NY Close — TradingView OANDA/FXCM/Pepperstone standardı) hizalı mumlar üretir.
      Kışın 22:00 UTC, yazın 21:00 UTC gün başlangıcı olur; Pazar cüce mumu oluşmaz.
    - Diğer tüm durumlarda 00:00 UTC hizalı standart gruplama kullanılır.
    """
    if len(df) == 0:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])

    rule = RESAMPLE_RULE_MAP.get(tf, "1h")
    work = df.copy()
    if work["timestamp"].dt.tz is None:
        work["timestamp"] = work["timestamp"].dt.tz_localize("UTC")
    else:
        work["timestamp"] = work["timestamp"].dt.tz_convert("UTC")
    work["_range"] = (work["high"] - work["low"]).clip(lower=0.0)

    if session_align == "ny_close" and tf in ("4h", "1d"):
        # NY yerel saatine çevir + 7 saat kaydır => 17:00 NY tam olarak 00:00 olur!
        ny_naive = work["timestamp"].dt.tz_convert("America/New_York").dt.tz_localize(None)
        work["_shifted"] = ny_naive + pd.Timedelta(hours=7)
        resampled = (
            work.set_index("_shifted")
            .resample(rule, label="left", closed="left")
            .agg(
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", "sum"),
                m1_count=("close", "count"),
                range_sum=("_range", "sum"),
            )
            .dropna(subset=["open", "high", "low", "close"])
            .reset_index()
        )
        if len(resampled) > 0:
            # Kaydırılmış bucket başlangıcından -7h -> gerçek America/New_York açılış saati -> UTC
            ny_open_naive = resampled["_shifted"] - pd.Timedelta(hours=7)
            resampled["timestamp"] = (
                ny_open_naive.dt.tz_localize(
                    "America/New_York",
                    ambiguous=False,
                    nonexistent="shift_forward",
                ).dt.tz_convert("UTC")
            )
    else:
        resampled = (
            work.set_index("timestamp")
            .resample(rule, label="left", closed="left")
            .agg(
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", "sum"),
                m1_count=("close", "count"),
                range_sum=("_range", "sum"),
            )
            .dropna(subset=["open", "high", "low", "close"])
            .reset_index()
        )

    if synthetic_vol and len(resampled) > 0 and float(resampled["volume"].sum()) <= 0.0:
        med_rng = float(resampled["range_sum"].median())
        scale = med_rng if med_rng > 0 else 1.0
        resampled["volume"] = (
            resampled["m1_count"].astype(float) * (1.0 + (resampled["range_sum"] / scale))
        ).round(1)

    return resampled[["timestamp", "open", "high", "low", "close", "volume"]]


def _parse_yahoo_json_to_df(data: dict[str, Any]) -> pd.DataFrame:
    res_list = (data.get("chart") or {}).get("result") or []
    if not res_list:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    res = res_list[0]
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens, highs, lows, closes = q.get("open") or [], q.get("high") or [], q.get("low") or [], q.get("close") or []
    vols = q.get("volume") or []
    rows = []
    for i, t in enumerate(ts):
        if i >= len(opens) or i >= len(closes):
            continue
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        v = vols[i] if i < len(vols) else 0
        if None in (o, h, l, c):
            continue
        o_f, h_f, l_f, c_f = float(o), float(h), float(l), float(c)
        rows.append(
            (
                datetime.fromtimestamp(int(t), tz=timezone.utc),
                o_f,
                max(o_f, h_f, l_f, c_f),
                min(o_f, h_f, l_f, c_f),
                c_f,
                float(v or 0.0),
            )
        )
    if not rows:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    return df.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp").reset_index(drop=True)
