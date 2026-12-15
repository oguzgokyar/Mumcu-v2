"""Modüler strateji yönetimi ve global ayarlar uç noktaları."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.backend.api.routers._shared import _ctx
from app.backend.common.types import GlobalSettings, StrategySettingUpdate

router = APIRouter()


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
