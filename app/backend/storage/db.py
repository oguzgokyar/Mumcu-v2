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


class DatabaseManager:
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

    def _row_to_trade(self, row: sqlite3.Row) -> TradeRecord:
        return TradeRecord(
            id=row["id"],
            signal_uid=row["signal_uid"],
            symbol=row["symbol"],
            strategy_id=row["strategy_id"],
            strategy_name=row["strategy_name"] or "",
            timeframe=row["timeframe"] or "15m",
            direction=Direction(row["direction"]),
            entry_price=row["entry_price"],
            stop_loss=row["stop_loss"],
            take_profit=row["take_profit"],
            lot_size=row["lot_size"],
            status=row["status"],
            entry_time=_parse_iso(row["entry_time"]) or self.clock.now(),
            exit_price=row["exit_price"],
            exit_time=_parse_iso(row["exit_time"]),
            pnl=row["pnl"],
            exit_reason=row["exit_reason"],
        )

    def invalidate_open_trades_cache(self) -> None:
        with self._lock:
            self._open_trades_cache = None

    def get_open_trades(self) -> list[TradeRecord]:
        with self._lock:
            if self._open_trades_cache is not None:
                return [t.model_copy() for t in self._open_trades_cache]
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM trades WHERE status = 'OPEN' ORDER BY entry_time DESC"
                ).fetchall()
            self._open_trades_cache = [self._row_to_trade(r) for r in rows]
            return [t.model_copy() for t in self._open_trades_cache]

    def get_trades(self, status: str | None = None, limit: int = 200) -> list[TradeRecord]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM trades WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status.upper(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [self._row_to_trade(r) for r in rows]

    def get_trade(self, trade_id: int) -> TradeRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
            return self._row_to_trade(row) if row else None

    def get_trade_by_ref(self, ref: str | int) -> TradeRecord | None:
        raw = str(ref).strip()
        if not raw:
            return None
        with self._lock, self._connect() as conn:
            if raw.isdigit():
                row = conn.execute("SELECT * FROM trades WHERE id = ?", (int(raw),)).fetchone()
                if row:
                    return self._row_to_trade(row)
            row = conn.execute(
                "SELECT * FROM trades WHERE signal_uid = ? ORDER BY id DESC LIMIT 1",
                (raw,),
            ).fetchone()
            return self._row_to_trade(row) if row else None

    def create_trade(self, trade: TradeRecord) -> TradeRecord:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO trades(
                    signal_uid, symbol, strategy_id, strategy_name, timeframe,
                    direction, entry_price, stop_loss, take_profit, lot_size,
                    status, entry_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                """,
                (
                    trade.signal_uid,
                    normalize_symbol(trade.symbol),
                    trade.strategy_id,
                    trade.strategy_name,
                    trade.timeframe,
                    trade.direction.value,
                    trade.entry_price,
                    trade.stop_loss,
                    trade.take_profit,
                    trade.lot_size,
                    _iso(trade.entry_time),
                ),
            )
            trade_id = int(cur.lastrowid)
            self._open_trades_cache = None
            row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
            return self._row_to_trade(row)

    def close_trade(
        self,
        trade_id: int,
        exit_price: float,
        pnl: float,
        exit_reason: str,
        exit_time: datetime | None = None,
    ) -> TradeRecord | None:
        closed_ts = _iso(exit_time or self.clock.now())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE trades
                SET status = 'CLOSED', exit_price = ?, exit_time = ?, pnl = ?, exit_reason = ?
                WHERE id = ? AND status = 'OPEN'
                """,
                (exit_price, closed_ts, round(pnl, 2), exit_reason, trade_id),
            )
            self._open_trades_cache = None
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()
            return self._row_to_trade(row) if row else None

    def get_realized_pnl_total(self) -> float:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(pnl), 0.0) AS total FROM trades WHERE status = 'CLOSED'"
            ).fetchone()
            return float(row["total"]) if row else 0.0

    def get_closed_trades_since(self, since_utc: datetime) -> list[TradeRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trades WHERE status = 'CLOSED' AND exit_time >= ? ORDER BY exit_time ASC",
                (_iso(since_utc),),
            ).fetchall()
            return [self._row_to_trade(r) for r in rows]

    def reset_paper_data(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM trades")
            conn.execute("DELETE FROM signals")
            conn.execute("DELETE FROM system_kv WHERE key IN ('symbol_cooldowns', 'traded_zones')")
            self._open_trades_cache = None

    # ---------- Signals ----------

    def _row_to_signal(self, row: sqlite3.Row) -> SignalRecord:
        raw_cl = row["checklist_json"] if "checklist_json" in row.keys() else None
        checklist: list[dict[str, Any]] = []
        if raw_cl:
            try:
                parsed = json.loads(raw_cl)
                if isinstance(parsed, list):
                    checklist = [c for c in parsed if isinstance(c, dict)]
            except Exception:
                checklist = []
        return SignalRecord(
            id=row["id"],
            signal_uid=row["signal_uid"],
            symbol=row["symbol"],
            strategy_id=row["strategy_id"],
            strategy_name=row["strategy_name"] or "",
            timeframe=row["timeframe"] or "15m",
            direction=Direction(row["direction"]),
            entry_price=row["entry_price"],
            stop_loss=row["stop_loss"],
            take_profit_1=row["take_profit_1"],
            take_profit_2=row["take_profit_2"],
            score=row["score"],
            reason=row["reason"] or "",
            status=row["status"],
            created_at=_parse_iso(row["created_at"]) or self.clock.now(),
            closed_at=_parse_iso(row["closed_at"]),
            expires_at=_parse_iso(row["expires_at"]),
            invalidation_reason=row["invalidation_reason"],
            zone_key=row["zone_key"],
            checklist=checklist,
        )

    def record_signal(self, sig: SignalRecord) -> SignalRecord:
        with self._lock, self._connect() as conn:
            if sig.zone_key:
                existing = conn.execute(
                    "SELECT * FROM signals WHERE status = 'ACTIVE' AND zone_key = ? LIMIT 1",
                    (sig.zone_key,),
                ).fetchone()
                if existing:
                    return self._row_to_signal(existing)

            cur = conn.execute(
                """
                INSERT INTO signals(
                    signal_uid, symbol, strategy_id, strategy_name, timeframe, direction,
                    entry_price, stop_loss, take_profit_1, take_profit_2, score, reason,
                    status, created_at, expires_at, zone_key, checklist_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?)
                """,
                (
                    sig.signal_uid,
                    normalize_symbol(sig.symbol),
                    sig.strategy_id,
                    sig.strategy_name,
                    sig.timeframe,
                    sig.direction.value,
                    sig.entry_price,
                    sig.stop_loss,
                    sig.take_profit_1,
                    sig.take_profit_2,
                    sig.score,
                    sig.reason,
                    _iso(sig.created_at),
                    _iso(sig.expires_at),
                    sig.zone_key,
                    json.dumps(sig.checklist or [], ensure_ascii=False),
                ),
            )
            sig_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM signals WHERE id = ?", (sig_id,)).fetchone()
            return self._row_to_signal(row)

    def get_signals(self, status: str | None = None, limit: int = 100) -> list[SignalRecord]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM signals WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status.upper(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM signals ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [self._row_to_signal(r) for r in rows]

    def get_signal(self, signal_id: int) -> SignalRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM signals WHERE id = ?", (signal_id,)).fetchone()
            return self._row_to_signal(row) if row else None

    def get_signal_by_ref(self, ref: str | int) -> SignalRecord | None:
        raw = str(ref).strip()
        if not raw:
            return None
        with self._lock, self._connect() as conn:
            if raw.isdigit():
                row = conn.execute("SELECT * FROM signals WHERE id = ?", (int(raw),)).fetchone()
                if row:
                    return self._row_to_signal(row)
            row = conn.execute(
                "SELECT * FROM signals WHERE signal_uid = ? LIMIT 1",
                (raw,),
            ).fetchone()
            return self._row_to_signal(row) if row else None

    def get_audit_for_item(
        self,
        *,
        trade_id: int | None = None,
        signal_uid: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        if trade_id is None and not signal_uid:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if trade_id is not None:
            clauses.append("trade_id = ?")
            params.append(int(trade_id))
        if signal_uid:
            clauses.append("signal_uid = ?")
            params.append(str(signal_uid))
        where = " OR ".join(clauses)
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM audit_events WHERE ({where}) ORDER BY id ASC LIMIT ?",
                tuple(params),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "ts": r["ts"],
                    "category": r["category"],
                    "event_type": r["event_type"],
                    "severity": r["severity"],
                    "symbol": r["symbol"],
                    "strategy_id": r["strategy_id"],
                    "signal_uid": r["signal_uid"],
                    "trade_id": r["trade_id"],
                    "summary": r["summary"],
                }
            )
        return out

    def update_signal_status(
        self,
        signal_id: int,
        status: str,
        invalidation_reason: str | None = None,
    ) -> SignalRecord | None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE signals
                SET status = ?, closed_at = ?, invalidation_reason = COALESCE(?, invalidation_reason)
                WHERE id = ?
                """,
                (status, _iso(self.clock.now()), invalidation_reason, signal_id),
            )
            row = conn.execute("SELECT * FROM signals WHERE id = ?", (signal_id,)).fetchone()
            return self._row_to_signal(row) if row else None

    # ---------- Audit Events ----------

    def log_audit(
        self,
        category: str,
        event_type: str,
        summary: str,
        severity: str = "INFO",
        symbol: str | None = None,
        strategy_id: str | None = None,
        signal_uid: str | None = None,
        trade_id: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = _iso(self.clock.now()) or datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_events(
                    ts, category, event_type, severity, symbol, strategy_id,
                    signal_uid, trade_id, summary, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    category,
                    event_type,
                    severity,
                    normalize_symbol(symbol) if symbol else None,
                    strategy_id,
                    signal_uid,
                    trade_id,
                    summary,
                    json.dumps(details, ensure_ascii=False) if details else None,
                ),
            )
            event_id = int(cur.lastrowid)
        return {
            "id": event_id,
            "ts": ts,
            "category": category,
            "event_type": event_type,
            "severity": severity,
            "symbol": normalize_symbol(symbol) if symbol else None,
            "strategy_id": strategy_id,
            "signal_uid": signal_uid,
            "trade_id": trade_id,
            "summary": summary,
            "details": details or {},
        }

    def get_audit_events(self, limit: int = 100, symbol: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM audit_events WHERE symbol = ? ORDER BY id DESC LIMIT ?",
                    (normalize_symbol(symbol), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_events ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "ts": r["ts"],
                    "category": r["category"],
                    "event_type": r["event_type"],
                    "severity": r["severity"],
                    "symbol": r["symbol"],
                    "strategy_id": r["strategy_id"],
                    "signal_uid": r["signal_uid"],
                    "trade_id": r["trade_id"],
                    "summary": r["summary"],
                    "details": json.loads(r["details_json"]) if r["details_json"] else {},
                }
            )
        return out

    # ---------- Backtest Runs ----------

    def save_backtest_run(
        self,
        run_id: str,
        symbol: str,
        timeframe: str,
        source: str,
        strategies: list[str],
        request_payload: dict[str, Any],
        summary_payload: dict[str, Any],
        result_payload: dict[str, Any],
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO backtest_runs(
                    id, created_at, symbol, timeframe, source,
                    strategies_json, request_json, summary_json, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    _iso(self.clock.now()),
                    normalize_symbol(symbol),
                    timeframe,
                    source,
                    json.dumps(strategies),
                    json.dumps(request_payload, ensure_ascii=False),
                    json.dumps(summary_payload, ensure_ascii=False),
                    json.dumps(result_payload, ensure_ascii=False),
                ),
            )

    def list_backtest_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, symbol, timeframe, source, strategies_json, summary_json "
                "FROM backtest_runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "created_at": r["created_at"],
                "symbol": r["symbol"],
                "timeframe": r["timeframe"],
                "source": r["source"],
                "strategies": json.loads(r["strategies_json"]),
                "summary": json.loads(r["summary_json"]),
            }
            for r in rows
        ]

    def get_backtest_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM backtest_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if not row:
                return None
            payload = json.loads(row["result_json"])
        return self._attach_backtest_annotations(run_id, payload)

    def get_backtest_request(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT request_json FROM backtest_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if not row:
                return None
            return json.loads(row["request_json"])

    # ---------- Backtest Etiket Sekmeleri & İşlem Notları ----------

    def list_backtest_tags(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, tag_name, color, created_at FROM backtest_run_tags "
                "WHERE run_id = ? ORDER BY created_at ASC, tag_name ASC",
                (run_id,),
            ).fetchall()
        return [
            {
                "run_id": r["run_id"],
                "name": r["tag_name"],
                "color": r["color"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def upsert_backtest_tag(self, run_id: str, tag_name: str, color: str = "blue") -> list[dict[str, Any]]:
        clean = tag_name.strip()
        if not clean:
            raise ValueError("Etiket adı boş olamaz")
        if len(clean) > 36:
            clean = clean[:36]
        now_iso = _iso(self.clock.now()) or datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO backtest_run_tags(run_id, tag_name, color, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id, tag_name) DO UPDATE SET color = excluded.color
                """,
                (run_id, clean, color or "blue", now_iso),
            )
        return self.list_backtest_tags(run_id)

    def delete_backtest_tag(self, run_id: str, tag_name: str) -> list[dict[str, Any]]:
        clean = tag_name.strip()
        now_iso = _iso(self.clock.now()) or datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM backtest_run_tags WHERE run_id = ? AND tag_name = ?",
                (run_id, clean),
            )
            ann_rows = conn.execute(
                "SELECT trade_uid, tags_json FROM backtest_trade_annotations WHERE run_id = ?",
                (run_id,),
            ).fetchall()
            for ar in ann_rows:
                tags = json.loads(ar["tags_json"] or "[]")
                if clean in tags:
                    next_tags = [t for t in tags if t != clean]
                    conn.execute(
                        "UPDATE backtest_trade_annotations SET tags_json = ?, updated_at = ? WHERE trade_uid = ?",
                        (json.dumps(next_tags, ensure_ascii=False), now_iso, ar["trade_uid"]),
                    )
        return self.list_backtest_tags(run_id)

    def get_backtest_annotations(self, run_id: str) -> dict[str, dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT trade_uid, strategy_id, trade_id, tags_json, note, updated_at "
                "FROM backtest_trade_annotations WHERE run_id = ?",
                (run_id,),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out[r["trade_uid"]] = {
                "trade_uid": r["trade_uid"],
                "strategy_id": r["strategy_id"],
                "trade_id": r["trade_id"],
                "tags": json.loads(r["tags_json"] or "[]"),
                "note": r["note"] or "",
                "updated_at": r["updated_at"],
            }
        return out

    def upsert_trade_annotation(
        self,
        trade_uid: str,
        run_id: str,
        strategy_id: str,
        trade_id: int,
        tags: list[str],
        note: str = "",
    ) -> dict[str, Any]:
        clean_tags = list(dict.fromkeys(t.strip() for t in tags if t and t.strip()))
        now_iso = _iso(self.clock.now()) or datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            # İşleme eklenen yeni etiketleri otomatik olarak koşu etiket sekmelerine kaydet
            for tg in clean_tags:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO backtest_run_tags(run_id, tag_name, color, created_at)
                    VALUES (?, ?, 'blue', ?)
                    """,
                    (run_id, tg[:36], now_iso),
                )
            conn.execute(
                """
                INSERT INTO backtest_trade_annotations(
                    trade_uid, run_id, strategy_id, trade_id, tags_json, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_uid) DO UPDATE SET
                    tags_json = excluded.tags_json,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (
                    trade_uid,
                    run_id,
                    strategy_id,
                    int(trade_id),
                    json.dumps(clean_tags, ensure_ascii=False),
                    (note or "").strip()[:1000],
                    now_iso,
                ),
            )
        return {
            "trade_uid": trade_uid,
            "run_id": run_id,
            "strategy_id": strategy_id,
            "trade_id": int(trade_id),
            "tags": clean_tags,
            "note": (note or "").strip()[:1000],
            "updated_at": now_iso,
            "run_tags": self.list_backtest_tags(run_id),
        }

    def _attach_backtest_annotations(self, run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        run_tags = self.list_backtest_tags(run_id)
        anns = self.get_backtest_annotations(run_id)
        payload["run_tags"] = run_tags
        for res in payload.get("results") or []:
            sid = res.get("strategy_id") or ""
            tf = res.get("timeframe") or payload.get("primary_timeframe") or payload.get("timeframe") or "1h"
            for tr in res.get("trades") or []:
                uid = tr.get("trade_uid") or f"{run_id}:{sid}:{tr.get('id')}"
                tr["trade_uid"] = uid
                if not tr.get("timeframe"):
                    tr["timeframe"] = tf
                ann = anns.get(uid)
                tr["tags"] = list(ann["tags"]) if ann else list(tr.get("tags") or [])
                tr["note"] = ann["note"] if ann else str(tr.get("note") or "")
        return payload

    def find_backtest_trade_by_uid(
        self, trade_uid: str
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
        """`BT-XXXXXXXXXX:strategy_id:12` biçimindeki unik kimlikten (run, strategy_result, trade) döndürür."""
        clean = trade_uid.strip()
        parts = clean.split(":")
        if len(parts) < 3:
            return None
        run_id = parts[0]
        run_data = self.get_backtest_run(run_id)
        if not run_data:
            return None
        for res in run_data.get("results") or []:
            for tr in res.get("trades") or []:
                if tr.get("trade_uid") == clean:
                    return run_data, res, tr
        return None
