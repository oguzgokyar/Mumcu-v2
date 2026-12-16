"""Sinyal akışı, sinyal kokpiti ve manuel sinyal aksiyonları."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.backend.api.routers._shared import _EXIT_REASON_LABELS, _SIGNAL_REASON_LABELS, _ctx, _enrich_any_trade
from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.engine.ai_dossier import build_signal_item_dossier
from app.backend.engine.chart_overlays import (
    TF_SECONDS,
    build_cockpit_multi_decisions,
    build_strategy_chart_bundle,
    load_cockpit_window_bars,
)
from app.backend.engine.smc_causal import closed_only_bars, compute_smc_overlays
from app.backend.strategies.base import StrategyContext, empty_overlays
from app.backend.strategies.rsi2_ma200 import build_ma_overlay_lines

router = APIRouter()



@router.get("/signals")
async def get_signals(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
) -> dict[str, Any]:
    ctx = _ctx(request)
    signals = ctx.db.get_signals(status=status, limit=limit)
    return {"signals": [s.model_dump(mode="json") for s in signals]}


@router.get("/signals/feed")
async def get_signals_feed(
    request: Request,
    limit: int = Query(default=120, ge=10, le=400),
) -> dict[str, Any]:
    """Sinyaller sayfası sağ alt listesi için zenginleştirilmiş işlem + sinyal akışı."""
    ctx = _ctx(request)
    raw_trades = ctx.db.get_trades(status=None, limit=limit)
    raw_signals = ctx.db.get_signals(status=None, limit=limit)
    open_by_id = {t.id: t for t in ctx.autopilot.enrich_open_trades() if t.id is not None}

    sig_by_uid = {s.signal_uid: s for s in raw_signals}
    trade_by_sig_uid = {t.signal_uid: t for t in raw_trades if t.signal_uid}

    trades_out: list[dict[str, Any]] = []
    for t in raw_trades:
        item = _enrich_any_trade(t, open_by_id)
        linked_sig = sig_by_uid.get(t.signal_uid) or ctx.db.get_signal_by_ref(t.signal_uid)
        if linked_sig is not None:
            item["signal_score"] = linked_sig.score
            item["entry_reason"] = linked_sig.reason
        trades_out.append(item)

    # Açık işlemler en üstte, ardından en yeni kapalı işlemler
    trades_out.sort(key=lambda x: (0 if x["status"] == "OPEN" else 1, -int(x["id"] or 0)))

    signals_out: list[dict[str, Any]] = []
    for s in raw_signals:
        sd = s.model_dump(mode="json")
        lt = trade_by_sig_uid.get(s.signal_uid)
        sd["linked_trade_id"] = lt.id if lt else None
        if s.invalidation_reason:
            sd["invalidation_label"] = _SIGNAL_REASON_LABELS.get(
                s.invalidation_reason, s.invalidation_reason
            )
        signals_out.append(sd)

    return {
        "trades": trades_out,
        "signals": signals_out,
    }


@router.get("/signals/cockpit")
async def get_signals_cockpit(
    request: Request,
    kind: str = Query(default="trade"),
    ref: str = Query(...),
    strategy_id: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
) -> dict[str, Any]:
    """
    Sinyaller sayfası tek kaynaklı görünüm uç noktası.
    - Canlı Kokpit (/market/live-view) ve Backtest (/backtest/bars-window) ile aynı
      `chart_overlays.py` hattını kullanır.
    - Emrin/sinyalin kendi stratejisini ve o andaki diğer tüm stratejilerin durumunu (`all_decisions`)
      causal `cutoff_time` ile hesaplar.
    """
    ctx = _ctx(request)
    req_kind = kind.strip().lower()
    clean_ref = ref.strip()

    trade = None
    sig = None
    lifecycle_note: str | None = None

    if req_kind in ("trade", "position"):
        trade = ctx.db.get_trade_by_ref(clean_ref)
        if trade is None:
            sig = ctx.db.get_signal_by_ref(clean_ref)
            if sig is not None:
                req_kind = "signal"
    else:
        sig = ctx.db.get_signal_by_ref(clean_ref)
        if sig is None:
            trade = ctx.db.get_trade_by_ref(clean_ref)
            if trade is not None:
                req_kind = "position" if trade.status == "OPEN" else "trade"

    if trade is None and sig is None:
        raise HTTPException(status_code=404, detail=f"İşlem veya sinyal bulunamadı: {clean_ref}")

    ap_cfg = ctx.autopilot.get_autopilot_config()
    open_by_id = {t.id: t for t in ctx.autopilot.enrich_open_trades() if t.id is not None}

    if trade is not None:
        if req_kind == "position" and trade.status == "CLOSED":
            lifecycle_note = "Paylaşılan etkin işlem kapandı; kapanış grafiği ve sonucu gösteriliyor."
        resolved_kind = "position" if trade.status == "OPEN" else "trade"
        linked_sig = ctx.db.get_signal_by_ref(trade.signal_uid)
        enriched_trade = _enrich_any_trade(trade, open_by_id)
        if linked_sig is not None:
            enriched_trade["signal_score"] = linked_sig.score
            enriched_trade["entry_reason"] = linked_sig.reason

        norm = normalize_symbol(trade.symbol)
        spec = infer_instrument_spec(norm)
        own_strategy_id = trade.strategy_id
        own_tf = (trade.timeframe or "15m").lower()
        eff_tf = (timeframe or own_tf).lower()
        tf_sec = TF_SECONDS.get(eff_tf, 900)

        is_live = trade.status == "OPEN"
        if is_live:
            await ctx.router.ensure_subscribed([norm])
        entry_ep = int(trade.entry_time.timestamp())
        exit_ep = int(trade.exit_time.timestamp()) if trade.exit_time else None

        bars_padded, visible_bars, used_source = await load_cockpit_window_bars(
            ctx.router,
            symbol=norm,
            timeframe=eff_tf,
            entry_epoch=entry_ep,
            exit_epoch=exit_ep,
            is_live=is_live,
        )
        tick = (
            await ctx.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True)
            if is_live
            else None
        )

        # Emir açıldığı saniyede kapanmış olan son muma göre sıfır look-ahead fotoğrafı
        causal_cutoff = entry_ep - tf_sec
        vis_start = int(visible_bars[0].timestamp.timestamp()) if visible_bars else None
        selected_sid, decision_payload, all_decisions, overlays = await build_cockpit_multi_decisions(
            ctx.registry,
            ctx.settings,
            symbol=norm,
            timeframe=eff_tf,
            bars=bars_padded,
            strategy_id=strategy_id or own_strategy_id,
            live_price=trade.entry_price,
            tp_r_multiple=ap_cfg.tp_r_multiple,
            cutoff_time=causal_cutoff,
            visible_start_time=vis_start,
            router=ctx.router,
            is_live=is_live,
        )

        # Kendi stratejisi seçiliyse ve kayıt anı sinyal snapshot'ı varsa açıklamayı zenginleştir
        if (
            selected_sid == own_strategy_id
            and eff_tf == own_tf
            and linked_sig is not None
        ):
            if decision_payload is None:
                decision_payload = {
                    "strategy_id": own_strategy_id,
                    "strategy_name": trade.strategy_name or own_strategy_id,
                    "symbol": norm,
                    "timeframe": eff_tf,
                    "setup": trade.direction.value,
                    "score": linked_sig.score,
                    "stage_code": "READY",
                    "reason": linked_sig.reason,
                    "entry_price": trade.entry_price,
                    "stop_loss": trade.stop_loss,
                    "take_profit_1": trade.take_profit,
                    "take_profit_2": linked_sig.take_profit_2,
                    "score_breakdown": {},
                    "checklist": list(linked_sig.checklist or []),
                }
            else:
                if linked_sig.reason:
                    decision_payload["reason"] = linked_sig.reason
                if linked_sig.score:
                    decision_payload["score"] = linked_sig.score
                if linked_sig.checklist:
                    decision_payload["checklist"] = list(linked_sig.checklist)
                decision_payload["setup"] = trade.direction.value
                decision_payload["entry_price"] = trade.entry_price
                decision_payload["stop_loss"] = trade.stop_loss
                decision_payload["take_profit_1"] = trade.take_profit

        chart_trade = None
        open_positions: list[dict[str, Any]] = []
        if trade.status == "CLOSED":
            chart_trade = {
                "id": trade.id or 0,
                "trade_uid": trade.signal_uid,
                "strategy_id": trade.strategy_id,
                "strategy_name": trade.strategy_name,
                "symbol": norm,
                "timeframe": own_tf,
                "direction": trade.direction.value,
                "entry_time": entry_ep,
                "exit_time": exit_ep or (entry_ep + tf_sec),
                "entry_price": trade.entry_price,
                "exit_price": trade.exit_price if trade.exit_price is not None else trade.entry_price,
                "stop_loss": trade.stop_loss,
                "take_profit": trade.take_profit,
                "lot_size": trade.lot_size,
                "pnl": float(trade.pnl or 0.0),
                "r_multiple": float(enriched_trade.get("r_multiple") or 0.0),
                "exit_reason": trade.exit_reason or "CLOSED",
                "reason": (linked_sig.reason if linked_sig else "") or "",
            }
        else:
            open_positions = [enriched_trade]

        audit_timeline = ctx.db.get_audit_for_item(
            trade_id=trade.id, signal_uid=trade.signal_uid
        )

        price_basis = (
            "MID (ScoreCM)"
            if ("biquote" in used_source or used_source == "cache") and spec.provider == "biquote"
            else ("LAST (Yahoo)" if "yahoo" in used_source or spec.provider == "yahoo" else "ARCHIVE")
        )

        return {
            "resolved_kind": resolved_kind,
            "lifecycle_note": lifecycle_note,
            "symbol": norm,
            "spec": spec.model_dump(),
            "timeframe": eff_tf,
            "own_strategy_id": own_strategy_id,
            "own_strategy_name": trade.strategy_name,
            "own_timeframe": own_tf,
            "selected_strategy_id": selected_sid,
            "source": used_source,
            "price_basis": price_basis,
            "is_live": is_live,
            "tick": tick.model_dump(mode="json") if tick else None,
            "bars": [b.to_chart_dict() for b in visible_bars],
            "overlays": overlays,
            "decision": decision_payload,
            "all_decisions": all_decisions,
            "trade": enriched_trade,
            "signal": linked_sig.model_dump(mode="json") if linked_sig else None,
            "chart_trade": chart_trade,
            "open_positions": open_positions,
            "audit_timeline": audit_timeline,
            "timestamp": ctx.clock.now().isoformat(),
        }

    # Sinyal odaklı görünüm (henüz emir açılmamış, süresi dolmuş veya iptal edilmiş sinyal)
    assert sig is not None
    linked_trade = ctx.db.get_trade_by_ref(sig.signal_uid)
    norm = normalize_symbol(sig.symbol)
    spec = infer_instrument_spec(norm)
    own_strategy_id = sig.strategy_id
    own_tf = (sig.timeframe or "15m").lower()
    eff_tf = (timeframe or own_tf).lower()
    tf_sec = TF_SECONDS.get(eff_tf, 900)

    is_live = sig.status == "ACTIVE"
    if is_live:
        await ctx.router.ensure_subscribed([norm])
    created_ep = int(sig.created_at.timestamp())
    closed_ep = int(sig.closed_at.timestamp()) if sig.closed_at else None

    bars_padded, visible_bars, used_source = await load_cockpit_window_bars(
        ctx.router,
        symbol=norm,
        timeframe=eff_tf,
        entry_epoch=created_ep,
        exit_epoch=created_ep,
        is_live=is_live,
        bars_before=55,
        bars_after=55,
    )
    tick = (
        await ctx.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True)
        if is_live
        else None
    )

    causal_cutoff = created_ep - tf_sec
    vis_start = int(visible_bars[0].timestamp.timestamp()) if visible_bars else None
    selected_sid, decision_payload, all_decisions, overlays = await build_cockpit_multi_decisions(
        ctx.registry,
        ctx.settings,
        symbol=norm,
        timeframe=eff_tf,
        bars=bars_padded,
        strategy_id=strategy_id or own_strategy_id,
        live_price=sig.entry_price,
        tp_r_multiple=ap_cfg.tp_r_multiple,
        cutoff_time=causal_cutoff,
        visible_start_time=vis_start,
        router=ctx.router,
        is_live=is_live,
    )

    if selected_sid == own_strategy_id and eff_tf == own_tf:
        if decision_payload is None:
            decision_payload = {
                "strategy_id": own_strategy_id,
                "strategy_name": sig.strategy_name or own_strategy_id,
                "symbol": norm,
                "timeframe": eff_tf,
                "setup": sig.direction.value,
                "score": sig.score,
                "stage_code": "READY",
                "reason": sig.reason,
                "entry_price": sig.entry_price,
                "stop_loss": sig.stop_loss,
                "take_profit_1": sig.take_profit_1,
                "take_profit_2": sig.take_profit_2,
                "score_breakdown": {},
                "checklist": list(sig.checklist or []),
            }
        else:
            if sig.reason:
                decision_payload["reason"] = sig.reason
            if sig.score:
                decision_payload["score"] = sig.score
            if sig.checklist:
                decision_payload["checklist"] = list(sig.checklist)
            decision_payload["setup"] = sig.direction.value
            decision_payload["entry_price"] = sig.entry_price
            decision_payload["stop_loss"] = sig.stop_loss
            decision_payload["take_profit_1"] = sig.take_profit_1

    sig_dict = sig.model_dump(mode="json")
    if sig.invalidation_reason:
        sig_dict["invalidation_label"] = _SIGNAL_REASON_LABELS.get(
            sig.invalidation_reason, sig.invalidation_reason
        )
    sig_dict["linked_trade_id"] = linked_trade.id if linked_trade else None

    audit_timeline = ctx.db.get_audit_for_item(
        trade_id=linked_trade.id if linked_trade else None,
        signal_uid=sig.signal_uid,
    )

    # Sinyal R:R kutusu sonraki 50 mumu kapatmasın: sinyalin kapanışına veya sinyalden ~6 mum sonrasına kadar uzansın
    vis_ts = [int(b.timestamp.timestamp()) for b in visible_bars]
    sig_bar_idx = 0
    for idx_b, t_val in enumerate(vis_ts):
        if t_val <= created_ep:
            sig_bar_idx = idx_b
    box_end_idx = min(len(vis_ts) - 1, sig_bar_idx + 6) if vis_ts else 0
    default_box_end = vis_ts[box_end_idx] if vis_ts else (created_ep + tf_sec * 4)
    if closed_ep and vis_ts:
        closed_bar_idx = sig_bar_idx
        for idx_b, t_val in enumerate(vis_ts):
            if t_val <= closed_ep:
                closed_bar_idx = idx_b
        end_ep = (
            closed_ep
            if (closed_bar_idx - sig_bar_idx) <= 14
            else default_box_end
        )
    else:
        end_ep = closed_ep or default_box_end

    chart_trade = (
        {
            "id": sig.id or 0,
            "trade_uid": sig.signal_uid,
            "strategy_id": sig.strategy_id,
            "strategy_name": sig.strategy_name,
            "symbol": norm,
            "timeframe": own_tf,
            "direction": sig.direction.value,
            "entry_time": created_ep,
            "exit_time": max(created_ep + tf_sec, end_ep),
            "entry_price": sig.entry_price,
            "exit_price": sig.entry_price,
            "stop_loss": sig.stop_loss,
            "take_profit": sig.take_profit_1,
            "lot_size": 0.0,
            "pnl": 0.0,
            "r_multiple": 0.0,
            "exit_reason": sig.invalidation_reason or sig.status,
            "reason": sig.reason,
        }
        if not is_live
        else None
    )

    return {
        "resolved_kind": "signal",
        "lifecycle_note": None,
        "symbol": norm,
        "spec": spec.model_dump(),
        "timeframe": eff_tf,
        "own_strategy_id": own_strategy_id,
        "own_strategy_name": sig.strategy_name,
        "own_timeframe": own_tf,
        "selected_strategy_id": selected_sid,
        "source": used_source,
        "price_basis": "SIGNAL",
        "is_live": is_live,
        "tick": tick.model_dump(mode="json") if tick else None,
        "bars": [b.to_chart_dict() for b in visible_bars],
        "overlays": overlays,
        "decision": decision_payload,
        "all_decisions": all_decisions,
        "trade": _enrich_any_trade(linked_trade, open_by_id) if linked_trade else None,
        "signal": sig_dict,
        "chart_trade": chart_trade,
        "open_positions": [],
        "audit_timeline": audit_timeline,
        "timestamp": ctx.clock.now().isoformat(),
    }


@router.get("/signals/dossier")
async def get_signal_dossier(
    request: Request,
    kind: str = Query(default="trade"),
    ref: str = Query(...),
    bars_before: int = Query(default=25, ge=5, le=120),
    bars_after: int = Query(default=15, ge=2, le=60),
) -> dict[str, Any]:
    """Backtest ile birebir aynı tek kaynaklı AI analiz paketini Sinyaller kayıtları için üretir."""
    ctx = _ctx(request)
    try:
        return await build_signal_item_dossier(
            ctx,
            kind=kind,
            ref=ref,
            bars_before=bars_before,
            bars_after=bars_after,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/signals/{signal_id}/execute")
async def execute_signal(
    signal_id: int,
    request: Request,
    force: bool = Query(default=False),
) -> dict[str, Any]:
    ctx = _ctx(request)
    res = await ctx.autopilot.execute_signal_manual(signal_id, force=force)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message", res.get("code", "İşlem açılamadı")))
    return res


@router.post("/signals/{signal_id}/dismiss")
async def dismiss_signal(signal_id: int, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    updated = ctx.db.update_signal_status(signal_id, "CANCELLED", invalidation_reason="USER_DISMISSED")
    if updated is None:
        raise HTTPException(status_code=404, detail="Sinyal bulunamadı")
    return {"signal": updated.model_dump(mode="json")}

