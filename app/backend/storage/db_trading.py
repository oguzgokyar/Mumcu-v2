"""SQLite trades, signals ve audit olayları için DatabaseManager mixin'i."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from app.backend.common.instruments import normalize_symbol
from app.backend.common.types import Direction, SignalRecord, TradeRecord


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


class TradingDbMixin:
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

