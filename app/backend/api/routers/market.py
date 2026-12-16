"""Piyasa, sağlık, izleme listesi ve canlı kokpit uç noktaları."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.backend.api.routers._shared import _ctx
from app.backend.common.instruments import infer_instrument_spec, list_catalog_instruments, normalize_symbol
from app.backend.common.market_context import (
    compute_prev_day_hl,
    detect_session,
    detect_smt_divergence,
    estimate_spread_pips,
)
from app.backend.engine.chart_overlays import build_cockpit_multi_decisions
from app.backend.engine.smc_causal import closed_only_bars

router = APIRouter()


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

    wants_dxy = norm in ("EURUSD", "XAUUSD", "GBPUSD", "XAGUSD")
    bars_coro = ctx.router.get_bars(
        norm,
        timeframe=timeframe,
        limit=limit,
        closed_only=False,
        cache_ttl_seconds=0.0 if fresh else 8.0,
    )
    tick_coro = ctx.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True)
    if wants_dxy:
        (bars, used_source), tick, (dxy_bars, _) = await asyncio.gather(
            bars_coro,
            tick_coro,
            ctx.router.get_bars("DXY", timeframe=timeframe, limit=80, closed_only=True),
        )
    else:
        (bars, used_source), tick = await asyncio.gather(bars_coro, tick_coro)
        dxy_bars = []

    if len(bars) < limit and ctx.router.archive.get_status(norm)["ready"]:
        arch_bars, _ = await ctx.router.archive.load_bars(
            norm, timeframe=timeframe, years=1, auto_sync=False, stitch_live=False
        )
        if arch_bars:
            first_live_ts = bars[0].timestamp if bars else None
            prefix = [b for b in arch_bars if first_live_ts is None or b.timestamp < first_live_ts]
            bars = (prefix + bars)[-limit:]
            used_source = f"archive+{used_source}"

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
        router=ctx.router,
        is_live=True,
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
    smt_info = detect_smt_divergence(norm, closed, dxy_bars, lookback=24) if wants_dxy else None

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


