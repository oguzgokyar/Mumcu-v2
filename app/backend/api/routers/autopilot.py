"""Çoklu tarayıcı, Paper Otopilot, pozisyonlar, işlemler ve denetim günlüğü."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.backend.api.routers._shared import _ctx, _enrich_any_trade
from app.backend.common.instruments import normalize_symbol
from app.backend.common.types import AutopilotConfig, ShieldConfig

router = APIRouter()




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


