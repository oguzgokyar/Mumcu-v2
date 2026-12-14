"""FastAPI REST API uç noktaları (/api/v1/*)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.backend.api.state import AppContext
from app.backend.common.instruments import (
    calculate_trade_metrics,
    infer_instrument_spec,
    list_catalog_instruments,
    normalize_symbol,
)
from app.backend.common.market_context import (
    compute_prev_day_hl,
    detect_session,
    detect_smt_divergence,
    estimate_spread_pips,
)
from app.backend.common.types import (
    AutopilotConfig,
    BacktestRequest,
    GlobalSettings,
    ShieldConfig,
    StrategySettingUpdate,
)
from app.backend.engine.chart_overlays import (
    TF_SECONDS,
    build_cockpit_multi_decisions,
    build_strategy_chart_bundle,
    load_cockpit_window_bars,
)
from app.backend.engine.smc_causal import (
    closed_only_bars,
    compute_smc_overlays,
)
from app.backend.providers.csv_provider import UPLOADS_DIR
from app.backend.strategies.base import StrategyContext, empty_overlays
from app.backend.strategies.rsi2_ma200 import build_ma_overlay_lines

router = APIRouter(prefix="/api/v1")


def _ctx(request: Request) -> AppContext:
    return request.app.state.ctx


# ---------- Sağlık & Durum ----------


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {
        "status": "ok",
        "ws_clients": ctx.ws_hub.client_count,
        "feed": ctx.router.status(),
        "strategies_count": len(ctx.registry.ids()),
        "watchlist_count": len(ctx.db.get_watchlist()),
        "timestamp": ctx.clock.now().isoformat(),
    }


@router.get("/feed/status")
async def feed_status(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {
        **ctx.router.status(),
        "ws_clients": ctx.ws_hub.client_count,
    }


@router.get("/news/upcoming")
async def news_upcoming(
    request: Request,
    symbol: str | None = Query(default=None),
    hours: int = Query(default=48, ge=1, le=168),
) -> dict[str, Any]:
    ctx = _ctx(request)
    return {
        "enabled": ctx.news_guard.enabled,
        "status": ctx.news_guard.status(),
        "events": ctx.news_guard.upcoming_high_impact(ctx.clock.now(), hours=hours, symbol=symbol),
    }


# ---------- Enstrümanlar & İzleme Listesi ----------


@router.get("/instruments/catalog")
async def instruments_catalog(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    watchlist = set(ctx.db.get_watchlist())
    items = []
    for spec in list_catalog_instruments():
        d = spec.model_dump()
        d["in_watchlist"] = spec.symbol in watchlist
        items.append(d)
    return {"instruments": items}


@router.get("/watchlist")
async def get_watchlist(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    symbols = ctx.db.get_watchlist()
    detailed = []
    for sym in symbols:
        spec = infer_instrument_spec(sym)
        tick = ctx.router.get_cached_tick(sym, max_age_seconds=300.0)
        detailed.append(
            {
                **spec.model_dump(),
                "price": tick.mid if tick else None,
                "bid": tick.bid if tick else None,
                "ask": tick.ask if tick else None,
                "spread_pips": tick.spread_pips if tick else 0.0,
                "price_source": tick.source if tick else None,
            }
        )
    return {"symbols": symbols, "items": detailed}


class WatchlistSymbolBody(BaseModel):
    symbol: str


@router.post("/watchlist/add")
async def add_watchlist(body: WatchlistSymbolBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    sym = normalize_symbol(body.symbol)
    if not sym or len(sym) > 20:
        raise HTTPException(status_code=400, detail="Geçersiz sembol")
    updated = ctx.db.add_watchlist_symbol(sym)
    await ctx.router.ensure_subscribed([sym])
    health = ctx.hydrator.inspect_symbol(sym)
    scheduled = ctx.hydrator.schedule_hydration([sym])
    return {
        "symbols": updated,
        "added": sym,
        "spec": infer_instrument_spec(sym).model_dump(),
        "data_health": health,
        "hydration_scheduled": bool(scheduled),
    }


@router.delete("/watchlist/{symbol}")
async def remove_watchlist(symbol: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    updated = ctx.db.remove_watchlist_symbol(symbol)
    return {"symbols": updated, "removed": normalize_symbol(symbol)}


# ---------- Canlı Grafik & Strateji Takip Görünümü ----------


@router.get("/market/live-view")
async def market_live_view(
    request: Request,
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="15m"),
    strategy_id: str | None = Query(default=None),
    limit: int = Query(default=300, ge=60, le=600),
    swing_length: int = Query(default=5, ge=2, le=20),
    fresh: bool = Query(default=False),
) -> dict[str, Any]:
    ctx = _ctx(request)
    norm = normalize_symbol(symbol)
    spec = infer_instrument_spec(norm)
    await ctx.router.ensure_subscribed([norm])

    bars, used_source = await ctx.router.get_bars(
        norm,
        timeframe=timeframe,
        limit=limit,
        closed_only=False,
        cache_ttl_seconds=0.0 if fresh else 8.0,
    )
    if len(bars) < limit and ctx.router.archive.get_status(norm)["ready"]:
        arch_bars, _ = await ctx.router.archive.load_bars(
            norm, timeframe=timeframe, years=1, auto_sync=False, stitch_live=False
        )
        if arch_bars:
            first_live_ts = bars[0].timestamp if bars else None
            prefix = [b for b in arch_bars if first_live_ts is None or b.timestamp < first_live_ts]
            bars = (prefix + bars)[-limit:]
            used_source = f"archive+{used_source}"
    tick = await ctx.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True)

    closed = closed_only_bars(bars)
    live_price = tick.mid if tick else (bars[-1].close if bars else 0.0)

    # Seçili stratejinin kendi gösterge yönergesi (build_overlays) + anlık değerlendirmesi (Tek Kaynak)
    ap_cfg = ctx.autopilot.get_autopilot_config()
    strat_id, decision_payload, all_decisions, overlays = await build_cockpit_multi_decisions(
        ctx.registry,
        ctx.settings,
        symbol=norm,
        timeframe=timeframe,
        bars=closed,
        strategy_id=strategy_id,
        live_price=live_price,
        tp_r_multiple=ap_cfg.tp_r_multiple,
    )

    open_positions = [
        t.model_dump(mode="json")
        for t in ctx.autopilot.enrich_open_trades()
        if t.symbol == norm
    ]
    active_signals = [
        s.model_dump(mode="json")
        for s in ctx.db.get_signals(status="ACTIVE", limit=50)
        if s.symbol == norm
    ]

    # Zengin piyasa bağlamı: Seans/Killzone, PDH/PDL, DXY SMT, Yaklaşan Haberler, Veri Sağlığı
    now_utc = ctx.clock.now()
    session_info = detect_session(now_utc)
    pdhl = compute_prev_day_hl(closed)
    smt_info = None
    if norm in ("EURUSD", "XAUUSD", "GBPUSD", "XAGUSD"):
        dxy_bars, _ = await ctx.router.get_bars("DXY", timeframe=timeframe, limit=80, closed_only=True)
        smt_info = detect_smt_divergence(norm, closed, dxy_bars, lookback=24)

    news_blk = ctx.news_guard.blocks_symbol(norm, now_utc)
    upcoming_news = ctx.news_guard.upcoming_high_impact(now_utc, hours=24, symbol=norm)[:4]
    nonzero_vol = sum(1 for b in closed if b.volume > 0)
    vol_pct = round((nonzero_vol / len(closed)) * 100.0, 1) if closed else 0.0

    price_basis = (
        "MID (ScoreCM)"
        if ("biquote" in used_source or used_source == "cache") and spec.provider == "biquote"
        else ("LAST (Yahoo)" if "yahoo" in used_source or spec.provider == "yahoo" else "CSV")
    )

    market_context = {
        "session": session_info,
        "prev_day_hl": pdhl,
        "smt": smt_info,
        "news_blackout": {"active": news_blk is not None, "reason": news_blk[1] if news_blk else None},
        "upcoming_news": upcoming_news,
        "estimated_spread_pips": tick.spread_pips if (tick and tick.spread_pips > 0) else estimate_spread_pips(norm, now_utc),
        "data_health": {
            "price_source": tick.source if tick else used_source,
            "bars_source": used_source,
            "price_basis": price_basis,
            "volume_coverage_pct": vol_pct,
            "news_ready": ctx.news_guard.status()["ready"],
            "dxy_connected": smt_info is not None,
        },
    }

    return {
        "symbol": norm,
        "spec": spec.model_dump(),
        "timeframe": timeframe,
        "source": used_source,
        "tick": tick.model_dump(mode="json") if tick else None,
        "bars": [b.to_chart_dict() for b in bars],
        "overlays": overlays,
        "selected_strategy_id": strat_id,
        "decision": decision_payload,
        "all_decisions": all_decisions,
        "open_positions": open_positions,
        "active_signals": active_signals,
        "market_context": market_context,
        "timestamp": now_utc.isoformat(),
    }


# ---------- Modüler Strateji Yönetimi & Merkezi Ayarlar ----------


@router.get("/strategies")
async def list_strategies(
    request: Request,
    include_disabled: bool = Query(default=True),
) -> dict[str, Any]:
    ctx = _ctx(request)
    return {
        "strategies": ctx.settings.list_enriched_strategies(include_disabled=include_disabled),
        "global_settings": ctx.settings.get_global_settings().model_dump(),
    }


@router.get("/strategies/templates")
async def list_strategy_templates(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"templates": ctx.registry.list_templates()}


@router.post("/strategies/reload")
async def reload_strategies(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    ctx.registry.discover()
    return {
        "reloaded": ctx.registry.ids(),
        "count": len(ctx.registry.ids()),
        "strategies": ctx.settings.list_enriched_strategies(include_disabled=True),
    }


class CustomStrategyBody(BaseModel):
    code: str
    overwrite_id: str | None = None


@router.post("/strategies/validate")
async def validate_custom_strategy(body: CustomStrategyBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        return await asyncio.to_thread(
            ctx.registry.validate_custom_source, body.code, body.overwrite_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/strategies/custom")
async def save_custom_strategy(body: CustomStrategyBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        res = await asyncio.to_thread(
            ctx.registry.save_custom_strategy, body.code, body.overwrite_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    sid = res["strategy_id"]
    ctx.autopilot._audit(
        category="STRATEGY",
        event_type="CUSTOM_SAVED",
        summary=f"Modüler strateji kaydedildi: {sid} ({res['file_name']})",
        strategy_id=sid,
    )
    return {
        **res,
        "strategy": ctx.settings.get_enriched_strategy(sid),
        "strategies": ctx.settings.list_enriched_strategies(include_disabled=True),
    }


@router.delete("/strategies/custom/{strategy_id}")
async def delete_custom_strategy(strategy_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        res = ctx.registry.delete_custom_strategy(strategy_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ctx.settings.remove_strategy_settings(strategy_id)
    ctx.autopilot._audit(
        category="STRATEGY",
        event_type="CUSTOM_DELETED",
        summary=f"Özel strateji silindi: {strategy_id}",
        strategy_id=strategy_id,
    )
    return {
        **res,
        "strategies": ctx.settings.list_enriched_strategies(include_disabled=True),
    }


@router.get("/strategies/{strategy_id}/source")
async def get_strategy_source(strategy_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    entry = ctx.registry.get_entry(strategy_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Strateji bulunamadı")
    return {
        "strategy_id": strategy_id,
        "file_name": entry.file_path.name,
        "is_builtin": entry.is_builtin,
        "code": ctx.registry.get_source_code(strategy_id),
    }


@router.put("/strategies/{strategy_id}/settings")
async def update_strategy_settings(
    strategy_id: str,
    body: StrategySettingUpdate,
    request: Request,
) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        updated = ctx.settings.update_strategy_settings(strategy_id, body)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"strategy": updated}


@router.post("/strategies/{strategy_id}/reset-defaults")
async def reset_strategy_defaults(strategy_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        updated = ctx.settings.reset_strategy_defaults(strategy_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"strategy": updated}


@router.put("/strategies/{strategy_id}/params")
async def update_strategy_params(
    strategy_id: str,
    params: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        updated = ctx.settings.update_strategy_settings(
            strategy_id, StrategySettingUpdate(params=params)
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"strategy_id": strategy_id, "params": updated["current_params"], "strategy": updated}


@router.get("/settings/global")
async def get_global_settings(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {
        "settings": ctx.settings.get_global_settings().model_dump(),
        "summary": ctx.autopilot.get_operations_summary(),
    }


@router.put("/settings/global")
async def update_global_settings(body: GlobalSettings, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    saved = ctx.settings.save_global_settings(body)
    ctx.autopilot._audit(
        category="SYSTEM",
        event_type="GLOBAL_SETTINGS_UPDATED",
        summary=(
            f"Global varsayılanlar güncellendi · Tarama: {saved.scan_timeframe_mode} "
            f"({saved.scan_interval_sec}sn), Risk %{saved.risk_pct}, R:R {saved.tp_r_multiple}"
        ),
    )
    return {
        "settings": saved.model_dump(),
        "summary": ctx.autopilot.get_operations_summary(),
    }


# ---------- Çoklu Tarayıcı Matrisi ----------


async def _run_scanner_for_timeframe(
    ctx: Any,
    symbols: list[str],
    sids: list[str],
    timeframe: str,
    tp_r_multiple: float,
) -> dict[str, Any]:
    eff_params = ctx.settings.get_all_effective_params()
    if timeframe.lower() == "auto":
        strat_tfs = {sid: ctx.settings.get_effective_timeframe(sid) for sid in sids}
        snapshot, _ = await ctx.scanner.scan_matrix_multi_tf(
            symbols=symbols,
            strategy_timeframes=strat_tfs,
            strategy_params=eff_params,
            tp_r_multiple=tp_r_multiple,
        )
    else:
        snapshot, _ = await ctx.scanner.scan_matrix(
            symbols=symbols,
            strategy_ids=sids,
            timeframe=timeframe,
            strategy_params=eff_params,
            tp_r_multiple=tp_r_multiple,
        )
    return snapshot


@router.get("/scanner/matrix")
async def get_scanner_matrix(
    request: Request,
    timeframe: str = Query(default="auto"),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    ctx = _ctx(request)
    if not refresh and ctx.scanner.last_snapshot.get("rows") and ctx.scanner.last_snapshot.get("timeframe") == timeframe:
        return ctx.scanner.last_snapshot
    cfg = ctx.autopilot.get_autopilot_config()
    active_ids = ctx.settings.get_active_strategy_ids() or ctx.registry.ids()
    snapshot = await _run_scanner_for_timeframe(
        ctx=ctx,
        symbols=ctx.db.get_watchlist(),
        sids=active_ids,
        timeframe=timeframe,
        tp_r_multiple=cfg.tp_r_multiple,
    )
    await ctx.ws_hub.broadcast("scanner_tick", snapshot)
    return snapshot


class ScannerRunBody(BaseModel):
    symbols: list[str] | None = None
    strategy_ids: list[str] | None = None
    timeframe: str = "auto"


@router.post("/scanner/scan")
async def run_scanner_now(body: ScannerRunBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    cfg = ctx.autopilot.get_autopilot_config()
    symbols = [normalize_symbol(s) for s in body.symbols] if body.symbols else ctx.db.get_watchlist()
    sids = body.strategy_ids or ctx.settings.get_active_strategy_ids() or ctx.registry.ids()
    snapshot = await _run_scanner_for_timeframe(
        ctx=ctx,
        symbols=symbols,
        sids=sids,
        timeframe=body.timeframe,
        tp_r_multiple=cfg.tp_r_multiple,
    )
    await ctx.ws_hub.broadcast("scanner_tick", snapshot)
    return snapshot


# ---------- Paper Otopilot, Pozisyonlar, Sinyaller ----------


@router.get("/autopilot/summary")
async def autopilot_summary(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return ctx.autopilot.get_operations_summary()


@router.put("/autopilot/config")
async def update_autopilot_config(cfg: AutopilotConfig, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    saved = ctx.autopilot.save_autopilot_config(cfg)
    return {"config": saved.model_dump(), "summary": ctx.autopilot.get_operations_summary()}


class ToggleBody(BaseModel):
    enabled: bool


@router.post("/autopilot/toggle")
async def toggle_autopilot(body: ToggleBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    cfg = ctx.autopilot.get_autopilot_config()
    cfg.enabled = body.enabled
    ctx.autopilot.save_autopilot_config(cfg)
    ctx.autopilot._audit(
        category="SYSTEM",
        event_type="AUTOPILOT_TOGGLE",
        summary=f"Paper Otopilot {'AÇILDI' if body.enabled else 'KAPATILDI'}",
        severity="INFO",
    )
    return ctx.autopilot.get_operations_summary()


@router.post("/autopilot/scan-now")
async def autopilot_scan_now(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return await ctx.autopilot.run_cycle()


@router.put("/autopilot/shields")
async def update_shields(cfg: ShieldConfig, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    saved = ctx.autopilot.save_shield_config(cfg)
    return {"shields": saved.model_dump()}


@router.post("/autopilot/circuit-override")
async def circuit_override_today(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    day_key = ctx.autopilot._day_start_utc(ctx.clock.now()).strftime("%Y-%m-%d")
    ctx.db.set_kv("circuit_override_day", day_key)
    ctx.autopilot._audit("RISK", "CIRCUIT_OVERRIDE", f"Devre kesici bugün ({day_key}) için manuel açıldı", severity="WARNING")
    return ctx.autopilot.get_operations_summary()


class WalletResetBody(BaseModel):
    initial_balance: float | None = None


@router.post("/autopilot/wallet/reset")
async def reset_wallet(body: WalletResetBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return ctx.autopilot.reset_wallet(body.initial_balance)


@router.post("/autopilot/panic-close")
async def panic_close(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return await ctx.autopilot.panic_close_all()


@router.get("/positions")
async def get_positions(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"positions": [t.model_dump(mode="json") for t in ctx.autopilot.enrich_open_trades()]}


@router.post("/positions/{trade_id}/close")
async def close_position(trade_id: int, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    res = await ctx.autopilot.close_single_position(trade_id)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message", "Kapatılamadı"))
    return res


_EXIT_REASON_LABELS: dict[str, str] = {
    "TP1_HIT": "TP1 Hedefine Ulaştı",
    "TP_HIT": "Take Profit Hedefine Ulaştı",
    "SL_HIT": "Stop Loss Tetiklendi",
    "MANUAL_CLOSE": "Manuel Olarak Kapatıldı",
    "PANIC_CLOSE": "Acil Tümünü Kapat ile Kapatıldı",
}

_SIGNAL_REASON_LABELS: dict[str, str] = {
    "TTL_EXPIRED": "Sinyal Geçerlilik Süresi Doldu",
    "PRICE_DRIFT": "Fiyat Giriş Bölgesinden Uzaklaştı",
    "SL_TOUCHED": "Emir Açılmadan SL Seviyesine Değdi",
    "TP_TOUCHED": "Emir Açılmadan TP Hedefine Ulaştı",
    "USER_DISMISSED": "Kullanıcı Tarafından Reddedildi",
}


def _enrich_any_trade(
    trade: Any,
    open_by_id: dict[int, Any],
) -> dict[str, Any]:
    if trade.status == "OPEN" and trade.id in open_by_id:
        d = open_by_id[trade.id].model_dump(mode="json")
    else:
        ref_px = trade.exit_price if (trade.exit_price and trade.exit_price > 0) else trade.entry_price
        calc_pnl, tp_val, sl_risk, _, _, _ = calculate_trade_metrics(
            trade.symbol,
            trade.direction,
            trade.entry_price,
            ref_px,
            trade.stop_loss,
            trade.take_profit,
            trade.lot_size,
        )
        real_pnl = trade.pnl if trade.pnl is not None else calc_pnl
        r_mult = round(real_pnl / sl_risk, 2) if sl_risk > 0 else 0.0
        d = trade.model_copy(
            update={
                "sl_risk_usd": sl_risk,
                "tp_val_usd": tp_val,
                "r_multiple": r_mult,
            }
        ).model_dump(mode="json")
    risk_pts = abs(float(trade.entry_price) - float(trade.stop_loss))
    rew_pts = abs(float(trade.take_profit) - float(trade.entry_price))
    spec = infer_instrument_spec(trade.symbol)
    d["planned_rr"] = round(rew_pts / risk_pts, 2) if risk_pts > 0 else 0.0
    d["risk_pips"] = round(risk_pts / spec.pip_size, 1) if spec.pip_size > 0 else 0.0
    if trade.exit_time and trade.entry_time:
        dur_sec = max(0, int((trade.exit_time - trade.entry_time).total_seconds()))
        d["duration_min"] = round(dur_sec / 60.0, 1)
    else:
        d["duration_min"] = None
    if trade.exit_reason:
        d["exit_reason_label"] = _EXIT_REASON_LABELS.get(trade.exit_reason, trade.exit_reason)
    return d


@router.get("/trades")
async def get_trades(
    request: Request,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    ctx = _ctx(request)
    trades = ctx.db.get_trades(status=status, limit=limit)
    open_by_id = {t.id: t for t in ctx.autopilot.enrich_open_trades() if t.id is not None}
    return {"trades": [_enrich_any_trade(t, open_by_id) for t in trades]}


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


@router.get("/audit")
async def get_audit(
    request: Request,
    limit: int = Query(default=80, ge=1, le=300),
    symbol: str | None = Query(default=None),
) -> dict[str, Any]:
    ctx = _ctx(request)
    return {
        "events": ctx.db.get_audit_events(limit=limit, symbol=symbol),
        "last_traces": ctx.autopilot.last_traces,
    }


# ---------- Backtest & CSV ----------


@router.get("/backtest/csv-files")
async def list_csv_files(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"files": ctx.router.csv.list_csv_files()}


@router.post("/backtest/upload-csv")
async def upload_csv(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Yalnızca .csv dosyası yüklenebilir")
    safe_name = Path(file.filename).name
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOADS_DIR / safe_name
    content = await file.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV dosyası 25 MB sınırını aşıyor")
    dest.write_bytes(content)
    return {"ok": True, "name": safe_name, "size": len(content)}


@router.post("/backtest/run")
async def run_backtest(body: BacktestRequest, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        return await ctx.backtest.run(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/backtest/runs")
async def list_backtest_runs(request: Request, limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"runs": ctx.db.list_backtest_runs(limit=limit)}


@router.get("/backtest/runs/{run_id}")
async def get_backtest_run(run_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    data = ctx.db.get_backtest_run(run_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Backtest koşusu bulunamadı")
    return data


class BacktestTagBody(BaseModel):
    name: str
    color: str = "blue"


@router.get("/backtest/runs/{run_id}/tags")
async def list_backtest_run_tags(run_id: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"run_id": run_id, "tags": ctx.db.list_backtest_tags(run_id)}


@router.post("/backtest/runs/{run_id}/tags")
async def create_backtest_run_tag(run_id: str, body: BacktestTagBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        tags = ctx.db.upsert_backtest_tag(run_id, body.name, body.color)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run_id": run_id, "tags": tags}


@router.delete("/backtest/runs/{run_id}/tags/{tag_name}")
async def delete_backtest_run_tag(run_id: str, tag_name: str, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    tags = ctx.db.delete_backtest_tag(run_id, tag_name)
    return {"run_id": run_id, "tags": tags}


class TradeAnnotationBody(BaseModel):
    run_id: str
    strategy_id: str
    trade_id: int
    tags: list[str] = []
    note: str = ""


@router.put("/backtest/trades/{trade_uid}/annotation")
async def update_trade_annotation(
    trade_uid: str,
    body: TradeAnnotationBody,
    request: Request,
) -> dict[str, Any]:
    ctx = _ctx(request)
    return ctx.db.upsert_trade_annotation(
        trade_uid=trade_uid,
        run_id=body.run_id,
        strategy_id=body.strategy_id,
        trade_id=body.trade_id,
        tags=body.tags,
        note=body.note,
    )


@router.get("/backtest/trades/{trade_uid}/dossier")
async def get_backtest_trade_dossier(
    trade_uid: str,
    request: Request,
    bars_before: int = Query(default=25, ge=5, le=120),
    bars_after: int = Query(default=10, ge=2, le=60),
) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        return await ctx.backtest.build_trade_dossier(
            trade_uid=trade_uid,
            bars_before=bars_before,
            bars_after=bars_after,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------- 4 Yıllık Tarihsel Arşiv ----------


@router.get("/historical/status")
async def historical_status(
    request: Request,
    symbol: str | None = Query(default=None),
) -> dict[str, Any]:
    ctx = _ctx(request)
    if symbol:
        return {"items": [ctx.router.archive.get_status(symbol)]}
    symbols = list(dict.fromkeys(["XAUUSD", "EURUSD", *ctx.db.get_watchlist()]))
    return {"items": [ctx.router.archive.get_status(s) for s in symbols]}


class HistoricalSyncBody(BaseModel):
    symbol: str
    years: int = 4
    force: bool = False


@router.post("/historical/sync")
async def historical_sync(body: HistoricalSyncBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    sym = normalize_symbol(body.symbol)
    status = await ctx.router.archive.sync_symbol(sym, years=max(1, min(10, body.years)), force=body.force)
    return {"status": status}


@router.get("/historical/news-status")
async def historical_news_status(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return {"status": ctx.news_guard.status()}


@router.post("/historical/sync-news")
async def historical_sync_news(request: Request, years: int = Query(default=4, ge=1, le=6)) -> dict[str, Any]:
    ctx = _ctx(request)
    status = await ctx.news_guard.sync_historical(years=years, symbols=ctx.db.get_watchlist())
    return {"status": status}


# ---------- Dinamik Çoklu-Parite Veri Sağlığı & Eksik Veri Tamamlama ----------


@router.get("/data/health")
async def data_health(
    request: Request,
    symbol: str | None = Query(default=None),
    years: int = Query(default=4, ge=1, le=10),
) -> dict[str, Any]:
    ctx = _ctx(request)
    if symbol:
        return ctx.hydrator.inspect_all([symbol], years=years)
    return ctx.hydrator.inspect_all(years=years)


class DataSyncMissingBody(BaseModel):
    symbol: str | None = None
    years: int = 4
    include_archive: bool = True
    include_calendar: bool = True
    background: bool = False


@router.post("/data/sync-missing")
async def data_sync_missing(body: DataSyncMissingBody, request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    years = max(1, min(10, int(body.years)))
    symbols = [normalize_symbol(body.symbol)] if body.symbol else ctx.db.get_watchlist()
    if body.background:
        scheduled = ctx.hydrator.schedule_hydration(
            symbols,
            years=years,
            include_archive=body.include_archive,
            include_calendar=body.include_calendar,
            force_schedule=True,
        )
        return {
            "mode": "background",
            "scheduled": scheduled,
            "health": ctx.hydrator.inspect_all(symbols, years=years),
        }
    return await ctx.hydrator.hydrate_symbols(
        symbols,
        years=years,
        include_archive=body.include_archive,
        include_calendar=body.include_calendar,
    )


@router.get("/backtest/bars-window")
async def backtest_bars_window(
    request: Request,
    symbol: str = Query(...),
    timeframe: str = Query(default="1h"),
    center_time: int = Query(...),
    span_bars: int = Query(default=160, ge=40, le=500),
    candle_align: str = Query(default="ny_close"),
    strategy_id: str | None = Query(default=None),
    run_id: str | None = Query(default=None),
    entry_time: int | None = Query(default=None),
) -> dict[str, Any]:
    ctx = _ctx(request)
    norm = normalize_symbol(symbol)
    tf = timeframe.lower()
    tf_sec = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}.get(
        tf, 3600
    )
    half = timedelta(seconds=tf_sec * span_bars)
    ma_pad = timedelta(seconds=tf_sec * 220)
    center_dt = datetime.fromtimestamp(center_time, tz=timezone.utc)
    align_mode = "utc" if candle_align == "utc" else "ny_close"
    bars_padded, _ = await ctx.router.archive.load_bars(
        symbol=norm,
        timeframe=tf,
        start_date=center_dt - half - ma_pad,
        end_date=center_dt + half,
        auto_sync=False,
        stitch_live=True,
        session_align=align_mode,
    )
    win_start = center_dt - half
    bars = [b for b in bars_padded if b.timestamp >= win_start]
    min_t = int(bars[0].timestamp.timestamp()) if bars else None

    # Canlı Kokpit ile birebir aynı tek kaynaklı overlay hattı (build_strategy_chart_bundle)
    strat = ctx.registry.get(strategy_id) if strategy_id else None
    if strat is not None and bars_padded:
        strat_params: dict[str, Any] | None = None
        tp_r_mult = ctx.autopilot.get_autopilot_config().tp_r_multiple
        if run_id:
            run_req = ctx.db.get_backtest_request(run_id)
            if isinstance(run_req, dict):
                tp_r_mult = float(run_req.get("tp_r_multiple", tp_r_mult) or tp_r_mult)
                req_params = run_req.get("strategy_params") or {}
                if isinstance(req_params, dict) and strat.id in req_params:
                    strat_params = req_params[strat.id]
        eff_params = ctx.settings.get_effective_params(strat.id, strat_params)
        _, overlays = await asyncio.to_thread(
            build_strategy_chart_bundle,
            strat,
            symbol=norm,
            timeframe=tf,
            bars=bars_padded,
            tp_r_multiple=tp_r_mult,
            params=eff_params,
            cutoff_time=(entry_time - 1) if entry_time else None,
            visible_start_time=min_t,
        )
    else:
        bundle = await asyncio.to_thread(compute_smc_overlays, bars, 5)
        overlays = dict(bundle["overlays"])

    return {
        "symbol": norm,
        "timeframe": tf,
        "strategy_id": strat.id if strat else None,
        "bars": [b.to_chart_dict() for b in bars],
        "overlays": overlays,
    }


# ---------- Sistem, Sürüm Kontrolü, Coolify Güncelleme & Yedekleme ----------


@router.get("/system/info")
async def system_info(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    info = ctx.updater.get_system_info()
    info["feed"] = ctx.router.status()
    info["ws_clients"] = ctx.ws_hub.client_count
    info["strategies_count"] = len(ctx.registry.ids())
    info["watchlist_count"] = len(ctx.db.get_watchlist())
    return info


@router.get("/system/updates/check")
async def system_check_updates(
    request: Request,
    force: bool = Query(default=False),
) -> dict[str, Any]:
    ctx = _ctx(request)
    return await ctx.updater.check_github_updates(force=force)


@router.post("/system/updates/deploy")
async def system_trigger_deploy(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        return await ctx.updater.trigger_coolify_deploy()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/system/backup/db")
async def system_backup_db(request: Request) -> FileResponse:
    ctx = _ctx(request)
    tmp_path = await asyncio.to_thread(ctx.db.create_backup_file)
    stamp = ctx.clock.now().strftime("%Y%m%d_%H%M%S")
    filename = f"smc_studio_backup_{stamp}.db"

    def _cleanup() -> None:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass

    return FileResponse(
        path=str(tmp_path),
        media_type="application/octet-stream",
        filename=filename,
        background=BackgroundTask(_cleanup),
    )


@router.get("/system/settings/export")
async def system_export_settings(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    return ctx.db.export_settings_bundle()


@router.post("/system/settings/import")
async def system_import_settings(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        res = ctx.db.import_settings_bundle(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Global ayarlar değişmiş olabileceğinden kalkan/news_guard senkronunu tazele
    ctx.settings.get_global_settings()
    ctx.db.log_audit(
        category="SYSTEM",
        event_type="SETTINGS_IMPORTED",
        severity="INFO",
        summary=f"Ayarlar içe aktarıldı ({', '.join(res['updated_keys'])})",
        details=res,
    )
    return res
