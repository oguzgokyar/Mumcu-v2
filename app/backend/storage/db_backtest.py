"""SQLite backtest koşuları, etiketler ve işlem notları için DatabaseManager mixin'i."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.backend.common.instruments import normalize_symbol
from app.backend.storage.db_trading import _iso


class BacktestDbMixin:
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
