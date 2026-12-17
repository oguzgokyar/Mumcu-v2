"""Paper Otopilot Motoru (Canlı işlem simülasyonu, fast-tick SL/TP, devre kesici).

Temel garantiler (Blueprint §0 & §7):
- Açık pozisyon SL/TP yönetimi ve sinyal TTL süpürmesi devre kesici aktifken bile ASLA durmaz.
- Hızlı tick yolu (_exit_lock + RAM open cache) DB'ye gitmeden <5 ms içinde SL/TP kontrol eder.
- Otopilot ve manuel sinyal uygulama aynı risk/lot/kalkan zincirini kullanır.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from app.backend.common.clock import Clock, SystemClock
from app.backend.common.instruments import (
    calculate_trade_metrics,
    normalize_symbol,
    risk_based_lot,
)
from app.backend.common.types import (
    AutopilotConfig,
    DecisionTrace,
    Direction,
    ShieldConfig,
    SignalRecord,
    StrategyDecision,
    TradeRecord,
)
from app.backend.engine.decision_chain import (
    build_signal_from_decision,
    evaluate_signal_lifecycle,
)
from app.backend.engine.device_gateway import DeviceGatewayBridge
from app.backend.engine.scanner import MultiAssetScanner
from app.backend.engine.settings_service import StrategySettingsService
from app.backend.engine.shields import (
    NewsGuard,
    evaluate_entry_shields,
    evaluate_exit,
    evaluate_risk_locks,
)
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry

EventHook = Callable[[str, dict[str, Any]], Awaitable[None] | None]


class PaperAutopilotEngine:
    def __init__(
        self,
        db: DatabaseManager,
        router: MarketDataRouter,
        registry: StrategyRegistry,
        scanner: MultiAssetScanner | None = None,
        clock: Clock | None = None,
        news_guard: NewsGuard | None = None,
        settings: StrategySettingsService | None = None,
        on_event: EventHook | None = None,
        bridge: DeviceGatewayBridge | None = None,
    ) -> None:
        self.db = db
        self.router = router
        self.registry = registry
        self.clock = clock or SystemClock()
        self.scanner = scanner or MultiAssetScanner(router=router, registry=registry, clock=self.clock)
        self.news_guard = news_guard or NewsGuard()
        self.settings = settings or StrategySettingsService(db=db, registry=registry, news_guard=self.news_guard)
        self.on_event = on_event
        self.bridge = bridge

        self._exit_lock = threading.Lock()
        self._cycle_lock = asyncio.Lock()
        self.last_traces: list[dict[str, Any]] = []
        self._prev_circuit_locked = False

    # ---------- Config ----------

    def get_autopilot_config(self) -> AutopilotConfig:
        g = self.settings.get_global_settings()
        raw = self.db.get_kv("autopilot_config", {})
        enabled_flag = bool(raw.get("enabled", False)) if isinstance(raw, dict) else False
        active_ap_strats = self.settings.get_active_strategy_ids(for_autopilot=True)
        return AutopilotConfig(
            enabled=enabled_flag,
            initial_balance=g.initial_balance,
            risk_pct=g.risk_pct,
            max_open_positions=g.max_open_positions,
            daily_drawdown_limit_pct=g.daily_drawdown_limit_pct,
            min_signal_score=g.min_signal_score,
            tp_r_multiple=g.tp_r_multiple,
            include_open_stop_risk=g.include_open_stop_risk,
            scan_timeframe_mode=g.scan_timeframe_mode,
            scan_timeframe=g.scan_timeframe,
            scan_interval_sec=g.scan_interval_sec,
            enabled_strategies=active_ap_strats,
        )

    def save_autopilot_config(self, cfg: AutopilotConfig) -> AutopilotConfig:
        g = self.settings.get_global_settings()
        g.initial_balance = cfg.initial_balance
        g.risk_pct = cfg.risk_pct
        g.max_open_positions = cfg.max_open_positions
        g.daily_drawdown_limit_pct = cfg.daily_drawdown_limit_pct
        g.min_signal_score = cfg.min_signal_score
        g.tp_r_multiple = cfg.tp_r_multiple
        g.include_open_stop_risk = cfg.include_open_stop_risk
        g.scan_timeframe_mode = cfg.scan_timeframe_mode
        g.scan_timeframe = cfg.scan_timeframe
        g.scan_interval_sec = cfg.scan_interval_sec
        self.db.set_kv("autopilot_config", cfg.model_dump())
        if cfg.enabled_strategies:
            enabled_set = set(cfg.enabled_strategies)
            from app.backend.common.types import StrategySettingUpdate
            for sid in self.registry.ids():
                ov = self.settings.get_strategy_override(sid)
                desired = sid in enabled_set
                if ov["autopilot_enabled"] != desired:
                    self.settings.update_strategy_settings(sid, StrategySettingUpdate(autopilot_enabled=desired))
        self.settings.save_global_settings(g)
        return self.get_autopilot_config()

    def get_shield_config(self) -> ShieldConfig:
        return self.settings.get_global_settings().shields

    def save_shield_config(self, cfg: ShieldConfig) -> ShieldConfig:
        return self.settings.save_shields_only(cfg).shields

    def get_strategy_params(self) -> dict[str, dict[str, Any]]:
        return self.settings.get_all_effective_params()

    def set_strategy_params(self, strategy_id: str, params: dict[str, Any]) -> dict[str, Any]:
        from app.backend.common.types import StrategySettingUpdate
        updated = self.settings.update_strategy_settings(strategy_id, StrategySettingUpdate(params=params))
        return updated["current_params"]

    # ---------- Helper: Emit ----------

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

    def _audit(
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
    ) -> None:
        ev = self.db.log_audit(
            category=category,
            event_type=event_type,
            summary=summary,
            severity=severity,
            symbol=symbol,
            strategy_id=strategy_id,
            signal_uid=signal_uid,
            trade_id=trade_id,
            details=details,
        )
        self._emit("audit_event", ev)

    # ---------- Operations Summary & Circuit Breaker ----------

    def _day_start_utc(self, now_utc: datetime) -> datetime:
        # Gün sınırı TSİ 00:00 = 21:00 UTC
        boundary = now_utc.replace(hour=21, minute=0, second=0, microsecond=0)
        if now_utc < boundary:
            boundary -= timedelta(days=1)
        return boundary

    def enrich_open_trades(self, price_overrides: dict[str, float] | None = None) -> list[TradeRecord]:
        open_trades = self.db.get_open_trades()
        enriched: list[TradeRecord] = []
        for t in open_trades:
            price = None
            if price_overrides and t.symbol in price_overrides:
                price = price_overrides[t.symbol]
            else:
                tick = self.router.get_cached_tick(t.symbol, max_age_seconds=300.0)
                if tick:
                    price = tick.mid
            curr = price if price and price > 0 else t.entry_price
            pnl, tp_val, sl_risk, _, _, _ = calculate_trade_metrics(
                t.symbol, t.direction, t.entry_price, curr, t.stop_loss, t.take_profit, t.lot_size
            )
            r_mult = round(pnl / sl_risk, 2) if sl_risk > 0 else 0.0
            enriched.append(
                t.model_copy(
                    update={
                        "current_price": curr,
                        "unrealized_pnl": pnl,
                        "sl_risk_usd": sl_risk,
                        "tp_val_usd": tp_val,
                        "r_multiple": r_mult,
                    }
                )
            )
        return enriched

    def get_operations_summary(self, price_overrides: dict[str, float] | None = None) -> dict[str, Any]:
        now = self.clock.now()
        cfg = self.get_autopilot_config()
        shield_cfg = self.get_shield_config()

        realized_total = self.db.get_realized_pnl_total()
        balance = round(cfg.initial_balance + realized_total, 2)

        open_trades = self.enrich_open_trades(price_overrides=price_overrides)
        floating_pnl = round(sum(t.unrealized_pnl or 0.0 for t in open_trades), 2)
        open_stop_risk = round(sum(t.sl_risk_usd or 0.0 for t in open_trades), 2)
        equity = round(balance + floating_pnl, 2)

        day_start = self._day_start_utc(now)
        today_closed = self.db.get_closed_trades_since(day_start)
        today_realized = round(sum(t.pnl or 0.0 for t in today_closed), 2)
        daily_net = round(today_realized + (-open_stop_risk if cfg.include_open_stop_risk else floating_pnl), 2)
        loss_limit = -round(cfg.initial_balance * (cfg.daily_drawdown_limit_pct / 100.0), 2)

        override_day = self.db.get_kv("circuit_override_day")
        today_key = day_start.strftime("%Y-%m-%d")
        circuit_active = (daily_net <= loss_limit) and (override_day != today_key)

        all_closed = self.db.get_trades(status="CLOSED", limit=500)
        wins = sum(1 for t in all_closed if (t.pnl or 0.0) > 0)
        win_rate = round((wins / len(all_closed)) * 100.0, 1) if all_closed else 0.0

        active_signals = self.db.get_signals(status="ACTIVE", limit=100)

        return {
            "autopilot_enabled": cfg.enabled,
            "initial_balance": cfg.initial_balance,
            "balance": balance,
            "equity": equity,
            "realized_pnl_total": round(realized_total, 2),
            "floating_pnl": floating_pnl,
            "open_stop_risk": open_stop_risk,
            "today_realized_pnl": today_realized,
            "daily_net": daily_net,
            "daily_loss_limit": loss_limit,
            "daily_circuit_breaker_active": circuit_active,
            "open_positions_count": len(open_trades),
            "max_open_positions": cfg.max_open_positions,
            "active_signals_count": len(active_signals),
            "closed_trades_count": len(all_closed),
            "win_rate_pct": win_rate,
            "risk_pct": cfg.risk_pct,
            "tp_r_multiple": cfg.tp_r_multiple,
            "scan_timeframe_mode": cfg.scan_timeframe_mode,
            "scan_timeframe": cfg.scan_timeframe,
            "scan_interval_sec": cfg.scan_interval_sec,
            "enabled_strategies": cfg.enabled_strategies,
            "shields": shield_cfg.model_dump(),
            "bridge": self.bridge.get_status() if self.bridge is not None else None,
            "timestamp": now.isoformat(),
        }

    # ---------- Fast-Path Exit Management ----------

    def _set_symbol_cooldown(self, symbol: str) -> None:
        shield_cfg = self.get_shield_config()
        cooldowns = self.db.get_kv("symbol_cooldowns", {}) or {}
        until = self.clock.now() + timedelta(minutes=shield_cfg.reentry_cooldown_min)
        cooldowns[normalize_symbol(symbol)] = until.isoformat()
        self.db.set_kv("symbol_cooldowns", cooldowns)

    def _mark_zone_traded(self, zone_key: str | None) -> None:
        if not zone_key:
            return
        zones = self.db.get_kv("traded_zones", {}) or {}
        zones[zone_key] = self.clock.now().isoformat()
        self.db.set_kv("traded_zones", zones)

    def _try_close_trade_at_price(self, trade: TradeRecord, price: float, reason: str) -> TradeRecord | None:
        assert trade.id is not None
        with self._exit_lock:
            pnl, _, _, _, _, _ = calculate_trade_metrics(
                trade.symbol,
                trade.direction,
                trade.entry_price,
                price,
                trade.stop_loss,
                trade.take_profit,
                trade.lot_size,
            )
            closed = self.db.close_trade(
                trade_id=trade.id,
                exit_price=price,
                pnl=pnl,
                exit_reason=reason,
                exit_time=self.clock.now(),
            )
            if closed is None:
                return None

        self._set_symbol_cooldown(closed.symbol)
        self._audit(
            category="TRADE",
            event_type="TRADE_CLOSED",
            summary=f"{closed.symbol} {closed.direction.value} kapandı ({reason}) · PnL: {closed.pnl:+.2f}$",
            severity="SUCCESS" if (closed.pnl or 0) >= 0 else "WARNING",
            symbol=closed.symbol,
            strategy_id=closed.strategy_id,
            signal_uid=closed.signal_uid,
            trade_id=closed.id,
            details={"exit_price": price, "pnl": closed.pnl, "reason": reason},
        )
        self._emit("positions_tick", {"action": "closed", "trade": closed.model_dump(mode="json")})
        if self.bridge is not None:
            self.bridge.schedule_close_position(closed, reason=reason)
        return closed

    def manage_symbol_on_tick(self, symbol: str, price: float) -> list[TradeRecord]:
        """Hızlı tick yolu (<5 ms): RAM cache'deki açık pozisyonlarda SL/TP kontrolü."""
        if price <= 0:
            return []
        norm = normalize_symbol(symbol)
        closed_list: list[TradeRecord] = []
        for trade in self.db.get_open_trades():
            if trade.symbol != norm:
                continue
            hit = evaluate_exit(trade.direction, trade.stop_loss, trade.take_profit, price)
            if hit is not None:
                reason, fill_price = hit
                closed = self._try_close_trade_at_price(trade, fill_price, reason)
                if closed is not None:
                    closed_list.append(closed)
        return closed_list

    async def manage_open_positions(self, price_overrides: dict[str, float] | None = None) -> list[TradeRecord]:
        """Güvenlik ağı: tüm açık pozisyonları taze fiyatla kontrol eder (devre kesici durdurmaz!)."""
        closed_all: list[TradeRecord] = []
        for trade in self.db.get_open_trades():
            if price_overrides and trade.symbol in price_overrides:
                price = price_overrides[trade.symbol]
            else:
                tick = await self.router.get_realtime_tick(trade.symbol, max_age_seconds=15.0)
                price = tick.mid if tick else None
            if price is None or price <= 0:
                continue
            hit = evaluate_exit(trade.direction, trade.stop_loss, trade.take_profit, price)
            if hit is not None:
                reason, fill_price = hit
                closed = self._try_close_trade_at_price(trade, fill_price, reason)
                if closed is not None:
                    closed_all.append(closed)
        return closed_all

    # ---------- Open Trade (Single Execution Point) ----------

    def _open_paper_trade(
        self,
        sig: SignalRecord,
        entry_price: float,
        source: str = "autopilot",
    ) -> TradeRecord:
        cfg = self.get_autopilot_config()
        equity = cfg.initial_balance + self.db.get_realized_pnl_total()
        lot = risk_based_lot(
            symbol=sig.symbol,
            direction=sig.direction,
            entry=entry_price,
            sl=sig.stop_loss,
            equity=equity,
            risk_pct=cfg.risk_pct,
        )
        trade = self.db.create_trade(
            TradeRecord(
                signal_uid=sig.signal_uid,
                symbol=sig.symbol,
                strategy_id=sig.strategy_id,
                strategy_name=sig.strategy_name,
                timeframe=sig.timeframe,
                direction=sig.direction,
                entry_price=entry_price,
                stop_loss=sig.stop_loss,
                take_profit=sig.take_profit_1,
                lot_size=lot,
                entry_time=self.clock.now(),
            )
        )
        if sig.id is not None:
            self.db.update_signal_status(sig.id, "EXECUTED")
        self._mark_zone_traded(sig.zone_key)
        self._audit(
            category="TRADE",
            event_type="TRADE_OPENED",
            summary=f"[{source.upper()}] {trade.symbol} {trade.direction.value} {trade.lot_size} lot @ {trade.entry_price:.5g} ({trade.strategy_name})",
            severity="INFO",
            symbol=trade.symbol,
            strategy_id=trade.strategy_id,
            signal_uid=trade.signal_uid,
            trade_id=trade.id,
            details={"sl": trade.stop_loss, "tp": trade.take_profit, "lot": trade.lot_size},
        )
        self._emit("positions_tick", {"action": "opened", "trade": trade.model_dump(mode="json")})
        if self.bridge is not None:
            self.bridge.schedule_open_order(trade, source=source)
        return trade

    # ---------- Sweep Active Signals ----------

    async def sweep_active_signals(self, price_overrides: dict[str, float] | None = None) -> int:
        now = self.clock.now()
        shield_cfg = self.get_shield_config()
        expired = 0
        for sig in self.db.get_signals(status="ACTIVE", limit=200):
            price = None
            if price_overrides and sig.symbol in price_overrides:
                price = price_overrides[sig.symbol]
            else:
                tick = self.router.get_cached_tick(sig.symbol, max_age_seconds=30.0)
                price = tick.mid if tick else None
            reason = evaluate_signal_lifecycle(
                sig,
                now,
                price,
                max_drift_r=shield_cfg.max_signal_drift_r,
            )
            if reason is not None and sig.id is not None:
                self.db.update_signal_status(sig.id, "EXPIRED", invalidation_reason=reason)
                expired += 1
        if expired > 0:
            self._emit("signals_tick", {"expired": expired})
        return expired

    # ---------- Main Cycle ----------

    async def run_cycle(
        self,
        price_overrides: dict[str, float] | None = None,
        symbols_override: list[str] | None = None,
    ) -> dict[str, Any]:
        if self._cycle_lock.locked():
            return {"status": "busy"}

        async with self._cycle_lock:
            now = self.clock.now()
            cfg = self.get_autopilot_config()
            shield_cfg = self.get_shield_config()
            watchlist = symbols_override or self.db.get_watchlist()
            strategy_ids = cfg.enabled_strategies or self.registry.ids()

            # 1. Çoklu sembol × çoklu strateji taraması (devre kesici taramayı ASLA durdurmaz)
            eff_params = self.get_strategy_params()
            if cfg.scan_timeframe_mode == "strategy_recommended" and len(strategy_ids) > 0:
                tf_groups: dict[str, list[str]] = {}
                for sid in strategy_ids:
                    tf_key = self.settings.get_effective_timeframe(sid)
                    tf_groups.setdefault(tf_key, []).append(sid)

                if len(tf_groups) == 1:
                    only_tf, only_sids = next(iter(tf_groups.items()))
                    snapshot, decisions = await self.scanner.scan_matrix(
                        symbols=watchlist,
                        strategy_ids=only_sids,
                        timeframe=only_tf,
                        strategy_params=eff_params,
                        tp_r_multiple=cfg.tp_r_multiple,
                    )
                else:
                    # Her strateji grubunu kendi önerilen zaman diliminde tara ve tek matriste birleştir
                    decisions = []
                    merged_rows: dict[str, dict[str, Any]] = {}
                    merged_strats: list[dict[str, Any]] = []
                    for tf_key, grp_sids in tf_groups.items():
                        sub_snap, sub_decs = await self.scanner.scan_matrix(
                            symbols=watchlist,
                            strategy_ids=grp_sids,
                            timeframe=tf_key,
                            strategy_params=eff_params,
                            tp_r_multiple=cfg.tp_r_multiple,
                        )
                        decisions.extend(sub_decs)
                        merged_strats.extend(sub_snap.get("strategies") or [])
                        for r in sub_snap.get("rows") or []:
                            sym = r["symbol"]
                            if sym not in merged_rows:
                                merged_rows[sym] = {**r, "cells": dict(r.get("cells") or {})}
                            else:
                                merged_rows[sym]["cells"].update(r.get("cells") or {})
                                merged_rows[sym]["best_score"] = max(
                                    merged_rows[sym]["best_score"], r["best_score"]
                                )
                                merged_rows[sym]["has_signal"] = (
                                    merged_rows[sym]["has_signal"] or r["has_signal"]
                                )
                    rows_out = sorted(
                        merged_rows.values(),
                        key=lambda x: (1 if x["has_signal"] else 0, x["best_score"]),
                        reverse=True,
                    )
                    snapshot = {
                        "updated_at": now.isoformat(),
                        "timeframe": "auto",
                        "strategies": merged_strats,
                        "rows": rows_out,
                        "signals_count": sum(1 for d in decisions if d.setup in (Direction.BUY, Direction.SELL)),
                    }
                    self.scanner.last_snapshot = snapshot
            else:
                snapshot, decisions = await self.scanner.scan_matrix(
                    symbols=watchlist,
                    strategy_ids=strategy_ids,
                    timeframe=cfg.scan_timeframe,
                    strategy_params=eff_params,
                    tp_r_multiple=cfg.tp_r_multiple,
                )

            # 2. Açık pozisyon yönetimi + sinyal TTL süpürmesi (HER ZAMAN çalışır)
            closed_trades = await self.manage_open_positions(price_overrides=price_overrides)
            expired_signals = await self.sweep_active_signals(price_overrides=price_overrides)

            # 3. Devre kesici kontrolü
            summary = self.get_operations_summary(price_overrides=price_overrides)
            locked = bool(summary["daily_circuit_breaker_active"])
            if locked != self._prev_circuit_locked:
                self._prev_circuit_locked = locked
                self._audit(
                    category="RISK",
                    event_type="CIRCUIT_LOCKED" if locked else "CIRCUIT_CLEARED",
                    summary="Günlük devre kesici AKTİF — yeni işlem engellendi" if locked else "Günlük devre kesici temizlendi",
                    severity="WARNING" if locked else "INFO",
                )

            cooldowns = self.db.get_kv("symbol_cooldowns", {}) or {}
            traded_zones = self.db.get_kv("traded_zones", {}) or {}

            open_trades = self.db.get_open_trades()
            open_symbols = {t.symbol for t in open_trades}
            open_count = len(open_trades)

            signals_created = 0
            trades_opened = 0
            traces: list[dict[str, Any]] = []

            # Yüksek puanlı kararları önce işle
            decisions.sort(key=lambda d: d.score, reverse=True)

            for dec in decisions:
                base_trace = DecisionTrace(
                    symbol=dec.symbol,
                    strategy_id=dec.strategy_id,
                    strategy_name=dec.strategy_name,
                    timeframe=dec.timeframe,
                    bar_time=dec.bar_time,
                    score=dec.score,
                    setup=dec.setup,
                    price=dec.entry_price,
                    stop_loss=dec.stop_loss,
                    take_profit=dec.take_profit_1,
                    timestamp=now,
                )

                if dec.stage_code == "NO_DATA":
                    base_trace.stage = "data"
                    base_trace.code = "NO_DATA"
                    base_trace.reason = dec.reason
                    traces.append(base_trace.model_dump(mode="json"))
                    continue

                is_ready = (
                    dec.setup in (Direction.BUY, Direction.SELL)
                    and dec.score >= cfg.min_signal_score
                    and dec.entry_price is not None
                    and dec.stop_loss is not None
                    and dec.take_profit_1 is not None
                )
                if not is_ready:
                    base_trace.stage = "setup"
                    base_trace.code = dec.stage_code
                    base_trace.reason = dec.reason
                    traces.append(base_trace.model_dump(mode="json"))
                    continue

                # Kalkanlar
                shield_blk = evaluate_entry_shields(
                    symbol=dec.symbol,
                    now_utc=now,
                    shield_cfg=shield_cfg,
                    cooldowns=cooldowns,
                    traded_zones=traded_zones,
                    zone_key=dec.zone_key,
                    news_guard=self.news_guard,
                )
                if shield_blk is not None:
                    base_trace.stage = "shields"
                    base_trace.code, base_trace.reason = shield_blk
                    traces.append(base_trace.model_dump(mode="json"))
                    continue

                # Canlı giriş fiyatı tazeliği
                if price_overrides and dec.symbol in price_overrides:
                    live_entry = price_overrides[dec.symbol]
                else:
                    tick = await self.router.get_realtime_tick(dec.symbol, max_age_seconds=15.0)
                    live_entry = tick.mid if tick else None

                if live_entry is None or live_entry <= 0:
                    base_trace.stage = "shields"
                    base_trace.code = "NO_LIVE_PRICE"
                    base_trace.reason = "Taze canlı fiyat alınamadı"
                    traces.append(base_trace.model_dump(mode="json"))
                    continue

                # Sinyal oluştur / kaydet
                dec_live = dec.model_copy(update={"entry_price": live_entry})
                sig = self.db.record_signal(
                    build_signal_from_decision(
                        dec_live,
                        now,
                        cap_at_next_h1_close=shield_cfg.cap_at_next_h1_close,
                    )
                )
                signals_created += 1

                # Risk kilitleri
                risk_blk = evaluate_risk_locks(
                    symbol=dec.symbol,
                    open_symbols=open_symbols,
                    open_count=open_count,
                    max_open_positions=cfg.max_open_positions,
                    autopilot_enabled=cfg.enabled,
                    circuit_locked=locked,
                    manual=False,
                )
                if risk_blk is not None:
                    base_trace.stage = "risk"
                    base_trace.code, base_trace.reason = risk_blk
                    traces.append(base_trace.model_dump(mode="json"))
                    continue

                # Paper emir aç
                self._open_paper_trade(sig, entry_price=live_entry, source="autopilot")
                open_symbols.add(dec.symbol)
                open_count += 1
                trades_opened += 1
                if dec.zone_key:
                    traded_zones[dec.zone_key] = now.isoformat()

                base_trace.stage = "order"
                base_trace.code = "OPENED"
                base_trace.reason = f"Paper emir açıldı @ {live_entry:.5g}"
                traces.append(base_trace.model_dump(mode="json"))

            self.last_traces = traces
            self._emit("scanner_tick", snapshot)
            if signals_created > 0 or trades_opened > 0 or closed_trades:
                self._emit("signals_tick", {"created": signals_created, "opened": trades_opened})

            return {
                "status": "ok",
                "symbols_scanned": len(watchlist),
                "decisions_evaluated": len(decisions),
                "signals_created": signals_created,
                "trades_opened": trades_opened,
                "trades_closed": len(closed_trades),
                "signals_expired": expired_signals,
                "circuit_locked": locked,
                "traces": traces,
                "timestamp": now.isoformat(),
            }

    # ---------- Manual Operations ----------

    async def execute_signal_manual(
        self,
        signal_id: int,
        force: bool = False,
        price_override: float | None = None,
    ) -> dict[str, Any]:
        sig = self.db.get_signal(signal_id)
        if sig is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "Sinyal bulunamadı"}
        if sig.status != "ACTIVE":
            return {"ok": False, "code": "SIGNAL_NOT_ACTIVE", "message": f"Sinyal durumu: {sig.status}"}

        now = self.clock.now()
        cfg = self.get_autopilot_config()
        shield_cfg = self.get_shield_config()

        if not force:
            blk = evaluate_entry_shields(
                symbol=sig.symbol,
                now_utc=now,
                shield_cfg=shield_cfg,
                cooldowns=self.db.get_kv("symbol_cooldowns", {}) or {},
                traded_zones=self.db.get_kv("traded_zones", {}) or {},
                zone_key=sig.zone_key,
                news_guard=self.news_guard,
            )
            if blk is not None:
                return {"ok": False, "code": blk[0], "message": blk[1]}

        summary = self.get_operations_summary()
        open_trades = self.db.get_open_trades()
        risk_blk = evaluate_risk_locks(
            symbol=sig.symbol,
            open_symbols={t.symbol for t in open_trades},
            open_count=len(open_trades),
            max_open_positions=cfg.max_open_positions,
            autopilot_enabled=True,
            circuit_locked=bool(summary["daily_circuit_breaker_active"]) and not force,
            manual=True,
        )
        if risk_blk is not None:
            return {"ok": False, "code": risk_blk[0], "message": risk_blk[1]}

        if price_override is not None and price_override > 0:
            live = price_override
        else:
            tick = await self.router.get_realtime_tick(sig.symbol, max_age_seconds=30.0, allow_fallback_cache=True)
            live = tick.mid if tick else sig.entry_price

        trade = self._open_paper_trade(sig, entry_price=live, source="manual")
        return {"ok": True, "trade": trade.model_dump(mode="json")}

    async def close_single_position(
        self,
        trade_id: int,
        reason: str = "MANUAL_CLOSE",
        price_override: float | None = None,
    ) -> dict[str, Any]:
        trade = self.db.get_trade(trade_id)
        if trade is None or trade.status != "OPEN":
            return {"ok": False, "message": "Açık pozisyon bulunamadı"}

        if price_override is not None and price_override > 0:
            price = price_override
        else:
            tick = await self.router.get_realtime_tick(trade.symbol, max_age_seconds=30.0, allow_fallback_cache=True)
            price = tick.mid if tick else trade.entry_price

        closed = self._try_close_trade_at_price(trade, price, reason)
        if closed is None:
            return {"ok": False, "message": "Pozisyon kapatılamadı"}
        return {"ok": True, "trade": closed.model_dump(mode="json")}

    async def panic_close_all(self) -> dict[str, Any]:
        closed: list[dict[str, Any]] = []
        for t in self.db.get_open_trades():
            if t.id is None:
                continue
            res = await self.close_single_position(t.id, reason="PANIC_CLOSE")
            if res.get("ok"):
                closed.append(res["trade"])
        cfg = self.get_autopilot_config()
        cfg.enabled = False
        self.save_autopilot_config(cfg)
        if self.bridge is not None and self.bridge.get_config().is_active:
            try:
                await self.bridge.set_kill_switch(active=True, scope="client")
            except Exception:
                pass
        self._audit("RISK", "PANIC_CLOSE", f"Acil kapatma: {len(closed)} pozisyon kapatıldı, otopilot durduruldu", severity="WARNING")
        return {"ok": True, "closed_count": len(closed), "closed": closed}

    def reset_wallet(self, new_balance: float | None = None) -> dict[str, Any]:
        self.db.reset_paper_data()
        cfg = self.get_autopilot_config()
        if new_balance is not None and new_balance > 0:
            cfg.initial_balance = float(new_balance)
            self.save_autopilot_config(cfg)
        self.db.set_kv("circuit_override_day", None)
        self._audit("SYSTEM", "WALLET_RESET", f"Paper cüzdan sıfırlandı ({cfg.initial_balance:.0f}$)", severity="INFO")
        return self.get_operations_summary()
