"""Çoklu Sembol × Çoklu Strateji Canlı Tarayıcı Matrisi."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from app.backend.common.clock import Clock, SystemClock
from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import Direction, StrategyDecision
from app.backend.engine.chart_overlays import filter_closed_htf_bars, load_htf_bars_for_strategies
from app.backend.engine.smc_causal import closed_only_bars
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.base import StrategyContext
from app.backend.strategies.registry import StrategyRegistry


class MultiAssetScanner:
    def __init__(
        self,
        router: MarketDataRouter,
        registry: StrategyRegistry,
        clock: Clock | None = None,
    ) -> None:
        self.router = router
        self.registry = registry
        self.clock = clock or SystemClock()
        # Kapanmış mum bazlı SMC önbelleği: (symbol, tf, last_closed_ts, bar_count) -> smc_cache
        self._smc_memo: dict[tuple[str, str, str, int], dict[tuple[int, bool], dict[str, Any]]] = {}
        self.last_snapshot: dict[str, Any] = {
            "updated_at": None,
            "timeframe": "15m",
            "strategies": [],
            "rows": [],
            "signals_count": 0,
        }

    async def scan_symbol(
        self,
        symbol: str,
        strategy_ids: list[str],
        timeframe: str = "15m",
        strategy_params: dict[str, dict[str, Any]] | None = None,
        tp_r_multiple: float = 2.0,
        limit: int = 300,
    ) -> tuple[dict[str, Any], list[StrategyDecision]]:
        norm = normalize_symbol(symbol)
        spec = infer_instrument_spec(norm)
        strats_params = [
            (s, (strategy_params or {}).get(sid, {}))
            for sid in strategy_ids
            if (s := self.registry.get(sid)) is not None
        ]
        (bars, src), tick, raw_htf = await asyncio.gather(
            self.router.get_bars(norm, timeframe=timeframe, limit=limit, closed_only=False),
            self.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True),
            load_htf_bars_for_strategies(
                self.router,
                symbol=norm,
                strategies_with_params=strats_params,
                ltf_timeframe=timeframe,
                is_live=True,
            ),
        )

        closed = closed_only_bars(bars)
        causal_htf = filter_closed_htf_bars(raw_htf, ltf_timeframe=timeframe, eval_bars=closed)
        live_price = tick.mid if tick else (bars[-1].close if bars else 0.0)
        prev_close = closed[-2].close if len(closed) >= 2 else (closed[-1].close if closed else live_price)
        change_pct = ((live_price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0

        # Kapanmış son mum değişmediyse SMC hesaplarını yeniden kullan (%100 sıfır look-ahead)
        if closed:
            memo_key = (norm, timeframe.lower(), closed[-1].timestamp.isoformat(), len(closed))
            shared_cache = self._smc_memo.get(memo_key)
            if shared_cache is None:
                if len(self._smc_memo) >= 128:
                    self._smc_memo.clear()
                shared_cache = {}
                self._smc_memo[memo_key] = shared_cache
        else:
            shared_cache = {}
        cells: dict[str, dict[str, Any]] = {}
        decisions: list[StrategyDecision] = []

        for sid in strategy_ids:
            strat = self.registry.get(sid)
            if strat is None:
                continue
            params = (strategy_params or {}).get(sid, {})
            ctx = StrategyContext(
                symbol=norm,
                timeframe=timeframe,
                bars=closed,
                live_price=live_price,
                tp_r_multiple=tp_r_multiple,
                params=params,
                smc_cache=shared_cache,
                htf_bars=causal_htf,
            )
            dec = await asyncio.to_thread(strat.evaluate, ctx)
            decisions.append(dec)
            cells[sid] = {
                "strategy_id": dec.strategy_id,
                "strategy_name": dec.strategy_name,
                "timeframe": timeframe,
                "setup": dec.setup.value,
                "score": dec.score,
                "stage_code": dec.stage_code,
                "reason": dec.reason,
                "entry_price": dec.entry_price,
                "stop_loss": dec.stop_loss,
                "take_profit_1": dec.take_profit_1,
                "zone_top": dec.zone_top,
                "zone_bottom": dec.zone_bottom,
                "bar_time": dec.bar_time.isoformat() if dec.bar_time else None,
            }

        best_score = max((c["score"] for c in cells.values()), default=0)
        has_signal = any(c["setup"] in ("BUY", "SELL") for c in cells.values())

        row = {
            "symbol": norm,
            "name": spec.name,
            "asset_class": spec.asset_class.value,
            "provider": spec.provider,
            "digits": spec.digits,
            "price": round(live_price, spec.digits) if live_price else None,
            "bid": round(tick.bid, spec.digits) if tick else None,
            "ask": round(tick.ask, spec.digits) if tick else None,
            "spread_pips": tick.spread_pips if tick else 0.0,
            "price_source": tick.source if tick else src,
            "change_pct": round(change_pct, 3),
            "bars_count": len(closed),
            "best_score": best_score,
            "has_signal": has_signal,
            "cells": cells,
        }
        return row, decisions

    async def scan_matrix(
        self,
        symbols: list[str],
        strategy_ids: list[str] | None = None,
        timeframe: str = "15m",
        strategy_params: dict[str, dict[str, Any]] | None = None,
        tp_r_multiple: float = 2.0,
    ) -> tuple[dict[str, Any], list[StrategyDecision]]:
        sids = strategy_ids or self.registry.ids()
        tasks = [
            self.scan_symbol(
                sym,
                strategy_ids=sids,
                timeframe=timeframe,
                strategy_params=strategy_params,
                tp_r_multiple=tp_r_multiple,
            )
            for sym in symbols
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        rows: list[dict[str, Any]] = []
        all_decisions: list[StrategyDecision] = []
        for item in results:
            if isinstance(item, Exception):
                continue
            row, decs = item
            rows.append(row)
            all_decisions.extend(decs)

        # Sinyali olan ve yüksek puanlı sembolleri üste sırala
        rows.sort(key=lambda r: (1 if r["has_signal"] else 0, r["best_score"]), reverse=True)
        signals_count = sum(1 for d in all_decisions if d.setup in (Direction.BUY, Direction.SELL))

        strat_cols = [
            {"id": s.id, "name": s.name, "category": s.category, "timeframe": timeframe}
            for s in (self.registry.get(sid) for sid in sids)
            if s is not None
        ]

        now_iso = self.clock.now().astimezone(timezone.utc).isoformat()
        snapshot = {
            "updated_at": now_iso,
            "timeframe": timeframe,
            "strategies": strat_cols,
            "rows": rows,
            "signals_count": signals_count,
        }
        self.last_snapshot = snapshot
        return snapshot, all_decisions

    async def scan_matrix_multi_tf(
        self,
        symbols: list[str],
        strategy_timeframes: dict[str, str],
        strategy_params: dict[str, dict[str, Any]] | None = None,
        tp_r_multiple: float = 2.0,
    ) -> tuple[dict[str, Any], list[StrategyDecision]]:
        """Her stratejiyi kendi varsayılan zaman diliminde tarayıp tek matriste birleştirir."""
        reg = getattr(self, "registry", None)
        ordered_sids = [
            sid for sid in strategy_timeframes if reg is None or reg.get(sid) is not None
        ]
        if not ordered_sids:
            return await self.scan_matrix(
                symbols=symbols,
                strategy_ids=[],
                timeframe="15m",
                strategy_params=strategy_params,
                tp_r_multiple=tp_r_multiple,
            )

        tf_groups: dict[str, list[str]] = {}
        for sid in ordered_sids:
            tf_key = strategy_timeframes[sid].lower()
            tf_groups.setdefault(tf_key, []).append(sid)

        if len(tf_groups) == 1:
            only_tf, only_sids = next(iter(tf_groups.items()))
            snap, decs = await self.scan_matrix(
                symbols=symbols,
                strategy_ids=only_sids,
                timeframe=only_tf,
                strategy_params=strategy_params,
                tp_r_multiple=tp_r_multiple,
            )
            snap["timeframe"] = "auto"
            self.last_snapshot = snap
            return snap, decs

        decisions: list[StrategyDecision] = []
        merged_rows: dict[str, dict[str, Any]] = {}
        strat_col_by_id: dict[str, dict[str, Any]] = {}

        tf_items = list(tf_groups.items())
        sub_results = await asyncio.gather(
            *(
                self.scan_matrix(
                    symbols=symbols,
                    strategy_ids=grp_sids,
                    timeframe=tf_key,
                    strategy_params=strategy_params,
                    tp_r_multiple=tp_r_multiple,
                )
                for tf_key, grp_sids in tf_items
            )
        )

        for sub_snap, sub_decs in sub_results:
            decisions.extend(sub_decs)
            for sc in sub_snap.get("strategies") or []:
                strat_col_by_id[sc["id"]] = sc
            for r in sub_snap.get("rows") or []:
                sym = r["symbol"]
                if sym not in merged_rows:
                    merged_rows[sym] = {**r, "cells": dict(r.get("cells") or {})}
                else:
                    merged_rows[sym]["cells"].update(r.get("cells") or {})
                    merged_rows[sym]["best_score"] = max(merged_rows[sym]["best_score"], r["best_score"])
                    merged_rows[sym]["has_signal"] = merged_rows[sym]["has_signal"] or r["has_signal"]

        rows_out = sorted(
            merged_rows.values(),
            key=lambda x: (1 if x["has_signal"] else 0, x["best_score"]),
            reverse=True,
        )
        merged_strats = [strat_col_by_id[sid] for sid in ordered_sids if sid in strat_col_by_id]
        now_iso = self.clock.now().astimezone(timezone.utc).isoformat()
        snapshot = {
            "updated_at": now_iso,
            "timeframe": "auto",
            "strategies": merged_strats,
            "rows": rows_out,
            "signals_count": sum(1 for d in decisions if d.setup in (Direction.BUY, Direction.SELL)),
        }
        self.last_snapshot = snapshot
        return snapshot, decisions
