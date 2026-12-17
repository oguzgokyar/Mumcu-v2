"""Backtest, tarihsel arşiv, veri sağlığı ve sistem yönetim uç noktaları."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.backend.api.routers._shared import _ctx
from app.backend.common.instruments import normalize_symbol
from app.backend.common.types import BacktestRequest
from app.backend.engine.chart_overlays import (
    _bisect_bar_index,
    build_strategy_chart_bundle,
    load_htf_bars_for_strategies,
)
from app.backend.engine.smc_causal import compute_smc_overlays
from app.backend.providers.csv_provider import UPLOADS_DIR

router = APIRouter()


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
    exit_time: int | None = Query(default=None),
) -> dict[str, Any]:
    ctx = _ctx(request)
    norm = normalize_symbol(symbol)
    tf = timeframe.lower()
    tf_sec = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}.get(
        tf, 3600
    )
    anchor_start = entry_time or center_time
    anchor_end = max(anchor_start, exit_time or center_time)
    bars_before = max(60, min(160, span_bars // 2))
    bars_after = max(45, min(120, span_bars // 2))
    warmup_bars = 240
    cal_mult = 6 if tf_sec <= 14400 else 2
    cal_pad = timedelta(days=6)
    start_dt = (
        datetime.fromtimestamp(anchor_start, tz=timezone.utc)
        - timedelta(seconds=tf_sec * (bars_before + warmup_bars) * cal_mult)
        - cal_pad
    )
    end_dt = min(
        datetime.now(timezone.utc),
        datetime.fromtimestamp(anchor_end, tz=timezone.utc)
        + timedelta(seconds=tf_sec * bars_after * cal_mult)
        + cal_pad,
    )
    align_mode = "utc" if candle_align == "utc" else "ny_close"
    bars_raw, _ = await ctx.router.archive.load_bars(
        symbol=norm,
        timeframe=tf,
        start_date=start_dt,
        end_date=end_dt,
        auto_sync=False,
        stitch_live=True,
        session_align=align_mode,
    )
    if bars_raw:
        e_idx = _bisect_bar_index(bars_raw, anchor_start)
        x_idx = max(e_idx, _bisect_bar_index(bars_raw, anchor_end))
        eval_start_idx = max(0, e_idx - bars_before - warmup_bars)
        vis_start_idx = max(0, e_idx - bars_before)
        vis_end_idx = min(len(bars_raw), x_idx + bars_after + 1)
        # Çok uzun işlemlerde giriş mumu daima görünür kalsın (en fazla 2000 görünür mum)
        if (vis_end_idx - vis_start_idx) > 2000:
            vis_end_idx = min(len(bars_raw), vis_start_idx + 2000)
        bars_padded = bars_raw[eval_start_idx:vis_end_idx]
        bars = bars_raw[vis_start_idx:vis_end_idx]
    else:
        bars_padded = []
        bars = []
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
        htf_bars = await load_htf_bars_for_strategies(
            ctx.router,
            symbol=norm,
            strategies_with_params=[(strat, eff_params)],
            is_live=False,
            anchor_start_epoch=anchor_start,
            anchor_end_epoch=entry_time or anchor_end,
            ltf_timeframe=tf,
        )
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
            htf_bars=htf_bars or None,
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
