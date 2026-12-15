"""SQLite (WAL) depolama katmanı + RAM açık işlem önbelleği.

Testlerde SMC_SQLITE_PATH env değişkeni veya doğrudan db_path argümanı ile
tamamen izole geçici veritabanı kullanılır.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.backend.common.clock import Clock, SystemClock
from app.backend.common.instruments import get_default_watchlist, normalize_symbol
from app.backend.common.types import Direction, SignalRecord, TradeRecord
from app.backend.storage.db_backtest import BacktestDbMixin
from app.backend.storage.db_trading import TradingDbMixin

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "smc_studio.db"

# SQLite şema sürümü (PRAGMA user_version).
# Mevcut tablolara kolon/dönüşüm eklendiğinde SCHEMA_VERSION artırılır ve
# ilgili adım _MIGRATIONS listesine eklenir; uygulama açılışında otomatik
# yedek alıp eksik adımları sırayla uygular.
SCHEMA_VERSION = 1
MigrationFn = Callable[[sqlite3.Connection], None]
_MIGRATIONS: list[tuple[int, str, MigrationFn]] = [
    # Örnek gelecek adım:
    # (2, "trades tablosuna notes kolonu ekle", _migrate_v2_trade_notes),
]

EXPORTABLE_SETTINGS_KEYS: tuple[str, ...] = (
    "watchlist_symbols",
    "global_settings",
    "autopilot_config",
    "shield_config",
    "strategy_settings",
    "strategy_params",
)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso(val: str | None) -> datetime | None:
    if not val:
        return None
    dt = datetime.fromisoformat(val)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class DatabaseManager(TradingDbMixin, BacktestDbMixin):
    def __init__(self, db_path: str | Path | None = None, clock: Clock | None = None) -> None:
        env_path = os.getenv("SMC_SQLITE_PATH")
        resolved = db_path or env_path or DEFAULT_DB_PATH
        self.db_path = Path(resolved)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.clock: Clock = clock or SystemClock()
        self._lock = threading.RLock()
        self._open_trades_cache: list[TradeRecord] | None = None
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS system_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_uid TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    strategy_name TEXT DEFAULT '',
                    timeframe TEXT DEFAULT '15m',
                    direction TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL NOT NULL,
                    lot_size REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    entry_time TEXT NOT NULL,
                    exit_price REAL,
                    exit_time TEXT,
                    pnl REAL,
                    exit_reason TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);
                CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);

                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_uid TEXT UNIQUE NOT NULL,
                    symbol TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    strategy_name TEXT DEFAULT '',
                    timeframe TEXT DEFAULT '15m',
                    direction TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit_1 REAL NOT NULL,
                    take_profit_2 REAL NOT NULL,
                    score INTEGER NOT NULL,
                    reason TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL,
                    closed_at TEXT,
                    expires_at TEXT,
                    invalidation_reason TEXT,
                    zone_key TEXT,
                    checklist_json TEXT DEFAULT '[]'
                );
                CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);
                CREATE INDEX IF NOT EXISTS idx_signals_symbol ON signals(symbol);
                CREATE INDEX IF NOT EXISTS idx_signals_status_symbol ON signals(status, symbol);

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    category TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'INFO',
                    symbol TEXT,
                    strategy_id TEXT,
                    signal_uid TEXT,
                    trade_id INTEGER,
                    summary TEXT NOT NULL,
                    details_json TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_events(ts DESC);

                CREATE TABLE IF NOT EXISTS backtest_runs (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    source TEXT NOT NULL,
                    strategies_json TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    result_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS backtest_run_tags (
                    run_id TEXT NOT NULL,
                    tag_name TEXT NOT NULL,
                    color TEXT NOT NULL DEFAULT 'blue',
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, tag_name)
                );
                CREATE INDEX IF NOT EXISTS idx_bt_tags_run ON backtest_run_tags(run_id);

                CREATE TABLE IF NOT EXISTS backtest_trade_annotations (
                    trade_uid TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    trade_id INTEGER NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    note TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bt_ann_run ON backtest_trade_annotations(run_id);
                """
            )
            # Mevcut v1 veritabanlarında signals.checklist_json kolonu yoksa güvenle ekle
            sig_cols = {r[1] for r in conn.execute("PRAGMA table_info(signals)").fetchall()}
            if "checklist_json" not in sig_cols:
                conn.execute("ALTER TABLE signals ADD COLUMN checklist_json TEXT DEFAULT '[]'")

            # Varsayılan watchlist
            cur = conn.execute("SELECT value FROM system_kv WHERE key = 'watchlist_symbols'")
            if cur.fetchone() is None:
                conn.execute(
                    "INSERT INTO system_kv(key, value) VALUES (?, ?)",
                    ("watchlist_symbols", json.dumps(get_default_watchlist())),
                )
        self.run_migrations()

    # ---------- Şema Migration & Yedekleme ----------

    def get_schema_version(self) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute("PRAGMA user_version;").fetchone()
            return int(row[0]) if row else 0

    def run_migrations(
        self,
        migrations: list[tuple[int, str, MigrationFn]] | None = None,
        target_version: int | None = None,
    ) -> list[int]:
        """Eksik şema sürüm yükseltmelerini otomatik yedek alarak sırayla uygular."""
        steps = sorted(migrations if migrations is not None else _MIGRATIONS, key=lambda x: x[0])
        target = target_version if target_version is not None else max(
            [SCHEMA_VERSION, *(ver for ver, _, _ in steps)]
        )
        applied: list[int] = []

        with self._lock:
            current = self.get_schema_version()
            if current == 0:
                # İlk kurulum veya sürüm etiketi henüz yazılmamış mevcut DB -> v1 olarak damgala
                with self._connect() as conn:
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")
                current = SCHEMA_VERSION

            pending = [(ver, desc, fn) for ver, desc, fn in steps if ver > current]
            if not pending:
                if current < target:
                    with self._connect() as conn:
                        conn.execute(f"PRAGMA user_version = {int(target)};")
                return applied

            # Yükseltme öncesi otomatik güvenlik yedeği
            backup_path = self._create_pre_migration_backup(current, target)
            logger.info(
                "DB migration başlıyor (v%s -> v%s, yedek: %s)",
                current,
                target,
                backup_path,
            )

            with self._connect() as conn:
                for ver, desc, fn in pending:
                    logger.info("Migration v%s uygulanıyor: %s", ver, desc)
                    fn(conn)
                    conn.execute(f"PRAGMA user_version = {int(ver)};")
                    conn.commit()
                    applied.append(ver)

                if target > (applied[-1] if applied else current):
                    conn.execute(f"PRAGMA user_version = {int(target)};")
                    conn.commit()

        return applied

    def _create_pre_migration_backup(self, from_ver: int, to_ver: int) -> Path:
        backups_dir = self.db_path.parent / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = self.clock.now().strftime("%Y%m%d_%H%M%S")
        dest = backups_dir / f"{self.db_path.stem}_pre_v{from_ver}_to_v{to_ver}_{stamp}.db"
        return self.create_backup_file(dest)

    def create_backup_file(self, dest_path: Path | None = None) -> Path:
        """SQLite online backup API ile WAL-güvenli tutarlı yedek dosyası oluşturur."""
        if dest_path is None:
            fd, raw = tempfile.mkstemp(prefix="smc_studio_backup_", suffix=".db")
            os.close(fd)
            target = Path(raw)
        else:
            target = Path(dest_path)
            target.parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            src_conn = self._connect()
            dst_conn = sqlite3.connect(str(target))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
        return target

    def get_db_stats(self) -> dict[str, Any]:
        """Veritabanı boyutu, şema sürümü ve tablo satır sayıları özeti."""
        size_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        counts: dict[str, int] = {}
        with self._lock, self._connect() as conn:
            ver_row = conn.execute("PRAGMA user_version;").fetchone()
            schema_ver = int(ver_row[0]) if ver_row else 0
            for tbl in (
                "trades",
                "signals",
                "audit_events",
                "backtest_runs",
                "backtest_trade_annotations",
                "system_kv",
            ):
                row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()
                counts[tbl] = int(row["cnt"]) if row else 0
        return {
            "path": str(self.db_path),
            "size_bytes": size_bytes,
            "size_mb": round(size_bytes / (1024 * 1024), 2),
            "schema_version": schema_ver,
            "counts": counts,
        }

    def export_settings_bundle(self) -> dict[str, Any]:
        """Taşınabilir ayarları (watchlist, otopilot, kalkan, strateji varsayılanları) dışa aktarır."""
        settings: dict[str, Any] = {}
        for key in EXPORTABLE_SETTINGS_KEYS:
            val = self.get_kv(key, None)
            if val is not None:
                settings[key] = val
        return {
            "format": "smc_studio_settings_v1",
            "exported_at": _iso(self.clock.now()),
            "schema_version": self.get_schema_version(),
            "settings": settings,
        }

    def import_settings_bundle(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Dışa aktarılan ayar JSON paketini doğrular ve system_kv içine yazar."""
        if not isinstance(payload, dict):
            raise ValueError("Geçersiz ayar paketi biçimi")
        raw_settings = payload.get("settings") if "settings" in payload else payload
        if not isinstance(raw_settings, dict):
            raise ValueError("Ayar paketi içinde 'settings' nesnesi bulunamadı")

        allowed = set(EXPORTABLE_SETTINGS_KEYS)
        updated: list[str] = []
        ignored: list[str] = []

        for key, value in raw_settings.items():
            if key not in allowed:
                ignored.append(str(key))
                continue
            if key == "watchlist_symbols":
                if not isinstance(value, list) or not value:
                    raise ValueError("watchlist_symbols boş olmayan bir liste olmalıdır")
                self.set_watchlist([str(s) for s in value])
            else:
                if not isinstance(value, dict):
                    raise ValueError(f"'{key}' bir JSON nesnesi olmalıdır")
                self.set_kv(key, value)
            updated.append(key)

        if not updated:
            raise ValueError("İçe aktarılacak geçerli ayar anahtarı bulunamadı")
        return {"ok": True, "updated_keys": updated, "ignored_keys": ignored}

    # ---------- KV ----------

    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM system_kv WHERE key = ?", (key,)).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row["value"])
            except json.JSONDecodeError:
                return row["value"]

    def set_kv(self, key: str, value: Any) -> None:
        encoded = json.dumps(value, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO system_kv(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, encoded),
            )

    # ---------- Watchlist ----------

    def get_watchlist(self) -> list[str]:
        items = self.get_kv("watchlist_symbols", None)
        if not isinstance(items, list) or not items:
            items = get_default_watchlist()
            self.set_kv("watchlist_symbols", items)
        return [normalize_symbol(s) for s in items]

    def set_watchlist(self, symbols: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for s in symbols:
            norm = normalize_symbol(s)
            if norm and norm not in seen:
                cleaned.append(norm)
                seen.add(norm)
        self.set_kv("watchlist_symbols", cleaned)
        return cleaned

    def add_watchlist_symbol(self, symbol: str) -> list[str]:
        sym = normalize_symbol(symbol)
        current = self.get_watchlist()
        if sym and sym not in current:
            current.append(sym)
            self.set_kv("watchlist_symbols", current)
        return current

    def remove_watchlist_symbol(self, symbol: str) -> list[str]:
        sym = normalize_symbol(symbol)
        current = [s for s in self.get_watchlist() if s != sym]
        self.set_kv("watchlist_symbols", current)
        return current

    # ---------- Trades (RAM Open Cache) ----------

