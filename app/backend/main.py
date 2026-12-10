"""SMC Studio FastAPI ana uygulaması (REST + WebSocket + Arka Plan Döngüleri)."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.backend.api.routes import router as api_router
from app.backend.api.state import AppContext, build_app_context
from app.backend.common.clock import Clock
from app.backend.storage.db import DatabaseManager

logger = logging.getLogger(__name__)
FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"


def create_app(
    db: DatabaseManager | None = None,
    clock: Clock | None = None,
    enable_background: bool | None = None,
) -> FastAPI:
    bg_enabled = (
        enable_background
        if enable_background is not None
        else os.getenv("SMC_DISABLE_BACKGROUND", "0") != "1"
    )
    ctx: AppContext = build_app_context(db=db, clock=clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks: list[asyncio.Task] = []
        if bg_enabled:
            ctx.hydrator.auto_schedule_enabled = True
            watchlist = ctx.db.get_watchlist()
            ctx.router.start_ws(watchlist)
            tasks.append(asyncio.create_task(ctx.coalescer.flush_loop(), name="ws_coalescer"))
            tasks.append(asyncio.create_task(_background_loop(ctx), name="market_background"))
        try:
            yield
        finally:
            await ctx.hydrator.cancel_all()
            for t in tasks:
                t.cancel()
            for t in tasks:
                try:
                    await t
                except asyncio.CancelledError:
                    pass
            if bg_enabled:
                await ctx.router.stop_ws()

    app = FastAPI(
        title="SMC Studio API",
        version="1.0.0",
        description="Modüler Çoklu Strateji SMC Canlı Takip, Tarayıcı, Paper Otopilot ve Backtest Platformu",
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router)

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ctx.ws_hub.connect(ws)
        try:
            # İlk bağlantıda mevcut özet ve taze tick'leri gönder
            await ws.send_json(
                {
                    "event": "hello",
                    "data": {
                        "summary": ctx.autopilot.get_operations_summary(),
                        "feed": ctx.router.status(),
                    },
                }
            )
            while True:
                # İstemci ping veya kontrol mesajı gönderebilir
                _ = await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            await ctx.ws_hub.disconnect(ws)

    # Derlenmiş frontend varsa doğrudan servis et
    if FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "ws":
                return {"detail": "Not found"}
            candidate = FRONTEND_DIST / full_path
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(FRONTEND_DIST / "index.html"))

    return app


async def _background_loop(ctx: AppContext) -> None:
    """
    Periyodik arka plan döngüsü:
    - Her 3 sn: açık pozisyon SL/TP güvenlik ağı + positions_tick yayını
    - Dinamik scan_interval_sec (Merkezi Ayarlardan): çoklu tarayıcı + otopilot döngüsü
    - Başlangıçta + saatte bir: ekonomik haber takvimi senkronizasyonu
    """
    import time

    tick_no = 0
    last_scan_epoch = 0.0
    await asyncio.sleep(1.5)
    try:
        wl = ctx.db.get_watchlist()
        await ctx.news_guard.sync_if_needed(symbols=wl)
        ctx.hydrator.schedule_hydration(wl)
    except Exception:
        pass

    while True:
        tick_no += 1
        try:
            # Açık pozisyon SL/TP güvenlik ağı + anlık PnL yayını
            open_trades = ctx.db.get_open_trades()
            if open_trades:
                await ctx.autopilot.manage_open_positions()
                enriched = [t.model_dump(mode="json") for t in ctx.autopilot.enrich_open_trades()]
                await ctx.ws_hub.broadcast(
                    "positions_tick",
                    {
                        "positions": enriched,
                        "summary": ctx.autopilot.get_operations_summary(),
                    },
                )

            # Merkezi ayardan gelen scan_interval_sec aralığıyla çoklu tarama + otopilot
            interval_sec = max(10, int(ctx.settings.get_global_settings().scan_interval_sec))
            now_ep = time.monotonic()
            if last_scan_epoch == 0.0 or (now_ep - last_scan_epoch) >= interval_sec:
                last_scan_epoch = now_ep
                await ctx.autopilot.run_cycle()

            # Saatte bir aktif izleme listesi için haber + tatil takvimi
            if tick_no % 1200 == 0:
                wl = ctx.db.get_watchlist()
                await ctx.news_guard.sync_if_needed(symbols=wl)
                # Günde bir (~24 saat) eksik arşiv / takvim kontrolü
                if tick_no % 28800 == 0:
                    ctx.hydrator.schedule_hydration(wl)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug("Arka plan döngü hatası: %s", exc)

        await asyncio.sleep(3.0)


app = create_app()
