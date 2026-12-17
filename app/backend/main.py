"""SMC Studio FastAPI ana uygulaması (REST + WebSocket + Arka Plan Döngüleri)."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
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
            await ctx.bridge.aclose()
            await ctx.router.aclose()

    app = FastAPI(
        title="SMC Studio API",
        version="2.0.0",
        description="Modüler Çoklu Strateji SMC Canlı Takip, Tarayıcı, Paper Otopilot ve Backtest Platformu",
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    # Opsiyonel uygulama içi Basic Auth (SMC_AUTH_USER & SMC_AUTH_PASSWORD tanımlıysa aktif)
    auth_user = (os.getenv("SMC_AUTH_USER") or "").strip()
    auth_pass = (os.getenv("SMC_AUTH_PASSWORD") or "").strip()
    auth_enabled = bool(auth_user and auth_pass)

    def _is_basic_authorized(auth_header: str | None) -> bool:
        if not auth_enabled:
            return True
        if not auth_header or not auth_header.startswith("Basic "):
            return False
        try:
            decoded = base64.b64decode(auth_header.split(" ", 1)[1].strip()).decode("utf-8")
            u, p = decoded.split(":", 1)
        except Exception:
            return False
        return secrets.compare_digest(u, auth_user) and secrets.compare_digest(p, auth_pass)

    if auth_enabled:
        @app.middleware("http")
        async def basic_auth_middleware(request: Request, call_next):
            # Healthcheck (Coolify/Docker) ve CORS preflight her zaman açık
            if request.url.path == "/api/v1/health" or request.method == "OPTIONS":
                return await call_next(request)
            if not _is_basic_authorized(request.headers.get("authorization")):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Kimlik doğrulama gerekli"},
                    headers={"WWW-Authenticate": 'Basic realm="SMC Studio"'},
                )
            return await call_next(request)

    cors_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]
    extra_origins = (os.getenv("SMC_CORS_ORIGINS") or "").strip()
    if extra_origins:
        for item in extra_origins.split(","):
            origin = item.strip().rstrip("/")
            if origin and origin not in cors_origins:
                cors_origins.append(origin)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    app.include_router(api_router)

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        if auth_enabled and not _is_basic_authorized(ws.headers.get("authorization")):
            await ws.close(code=1008)
            return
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

        dist_root = FRONTEND_DIST.resolve()

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "ws":
                return JSONResponse(status_code=404, content={"detail": "Not found"})
            if full_path and ":" not in full_path and ".." not in full_path:
                try:
                    candidate = (FRONTEND_DIST / full_path).resolve()
                    if candidate.is_relative_to(dist_root) and candidate.is_file():
                        return FileResponse(str(candidate))
                except OSError:
                    pass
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
