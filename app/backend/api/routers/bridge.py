"""Cihaz Köprüsü (Device Gateway -> Mobil MT5) REST API uç noktaları (/api/v1/bridge/*)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from app.backend.api.routers._shared import _ctx
from app.backend.engine.device_gateway import (
    DeviceGatewayConfigUpdate,
    DeviceGatewayError,
)

router = APIRouter(prefix="/bridge", tags=["bridge"])


class BridgeKillSwitchBody(BaseModel):
    active: bool
    scope: Literal["client", "global"] = "client"


@router.get("/status")
async def get_bridge_status(
    request: Request,
    probe: bool = Query(default=False, description="True ise uzak /healthz uç noktası da yoklanır"),
) -> dict[str, Any]:
    ctx = _ctx(request)
    status = ctx.bridge.get_status()
    if probe:
        try:
            status["gateway_health"] = await ctx.bridge.get_healthz()
            status["reachable"] = True
        except DeviceGatewayError as exc:
            status["gateway_health"] = None
            status["reachable"] = False
            status["probe_error"] = str(exc)
    return status


@router.put("/config")
async def update_bridge_config(
    body: DeviceGatewayConfigUpdate,
    request: Request,
) -> dict[str, Any]:
    ctx = _ctx(request)
    ctx.bridge.update_config(body)
    return ctx.bridge.get_status()


@router.get("/devices")
async def list_bridge_devices(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        devices = await ctx.bridge.list_devices()
        return {"devices": devices}
    except DeviceGatewayError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/positions/read")
async def read_bridge_mt5_positions(request: Request) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        return await ctx.bridge.read_positions()
    except DeviceGatewayError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/kill-switch")
async def set_bridge_kill_switch(
    body: BridgeKillSwitchBody,
    request: Request,
) -> dict[str, Any]:
    ctx = _ctx(request)
    try:
        res = await ctx.bridge.set_kill_switch(active=body.active, scope=body.scope)
        return {"ok": True, "response": res, "status": ctx.bridge.get_status()}
    except DeviceGatewayError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/screenshot")
async def get_bridge_screenshot(request: Request) -> Response:
    ctx = _ctx(request)
    try:
        png_bytes = await ctx.bridge.get_screenshot()
        return Response(content=png_bytes, media_type="image/png")
    except DeviceGatewayError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
