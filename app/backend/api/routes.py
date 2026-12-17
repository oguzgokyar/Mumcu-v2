"""FastAPI REST API ana yönlendiricisi (/api/v1/*)."""

from __future__ import annotations

from fastapi import APIRouter

from app.backend.api.routers import autopilot, backtest, bridge, market, notes, signals, strategies

router = APIRouter(prefix="/api/v1")
router.include_router(market.router)
router.include_router(strategies.router)
router.include_router(notes.router)
router.include_router(autopilot.router)
router.include_router(signals.router)
router.include_router(backtest.router)
router.include_router(bridge.router)
