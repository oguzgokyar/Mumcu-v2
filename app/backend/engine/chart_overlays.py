"""Tek Kaynaklı Strateji Grafik Gösterge Hattı (Single Source of Truth).

Canlı Kokpit (/market/live-view), Backtest son pencere (BacktestEngine.run),
Backtest geçmiş işlem penceresi (/backtest/bars-window) ve AI Dossier (/dossier)
aynı `build_strategy_chart_bundle` fonksiyonundan beslenir.

Bu sayede bir stratejinin gösterge veya görsel stil yönergesinde yapılan her
düzeltme ya da yenilik aynı anda hem Canlı Kokpite hem Backtest'e yansır.
"""

from __future__ import annotations

from typing import Any

from app.backend.common.types import OHLCVBar, StrategyDecision
from app.backend.engine.smc_causal import closed_only_bars
from app.backend.strategies.base import BaseStrategy, StrategyContext, empty_overlays


def _trim_indicator_lines(
    lines: list[dict[str, Any]],
    min_time: int | None,
) -> list[dict[str, Any]]:
    if min_time is None or not lines:
        return lines
    out: list[dict[str, Any]] = []
    for ln in lines:
        pts = ln.get("points") or []
        trimmed = [pt for pt in pts if int(pt.get("time", 0)) >= min_time]
        if trimmed:
            out.append({**ln, "points": trimmed})
    return out


def _trim_markers(
    markers: list[dict[str, Any]],
    min_time: int | None,
) -> list[dict[str, Any]]:
    if min_time is None or not markers:
        return markers
    return [mk for mk in markers if int(mk.get("time", 0)) >= min_time]


def build_strategy_chart_bundle(
    strategy: BaseStrategy | None,
    *,
    symbol: str,
    timeframe: str,
    bars: list[OHLCVBar],
    live_price: float | None = None,
    tp_r_multiple: float = 2.0,
    params: dict[str, Any] | None = None,
    smc_cache: dict[tuple[int, bool], dict[str, Any]] | None = None,
    cutoff_time: int | None = None,
    visible_start_time: int | None = None,
) -> tuple[StrategyDecision | None, dict[str, Any]]:
    """
    Seçili strateji için karar + grafik overlay paketini tek kaynaktan üretir.

    - `cutoff_time` None ise: tüm `bars` (kapanmış) üzerinden anlık değerlendirme + overlay.
    - `cutoff_time` verilirse (geçmiş backtest işlemi incelenirken):
      * Yapısal kurulum nesneleri (`fvgs`, `obs`, `bos_choch`, `liquidity`, `markers`, `decision`)
        yalnızca `timestamp <= cutoff_time` mumları üzerinde (sıfır look-ahead / causal) hesaplanır.
      * Sürekli indikatör çizgileri (`indicator_lines` — örn. 200MA, 5MA, HTF H/L) tüm
        görünür pencere boyunca kesintisiz çizilir ve `visible_start_time` sınırına kırpılır.
    """
    if strategy is None:
        return None, empty_overlays(None)

    closed = closed_only_bars(bars)
    if not closed:
        return None, empty_overlays(strategy.id)

    eff_params = dict(params or {})

    # 1. Değerlendirme & yapısal kurulum penceresi (causal kesim opsiyonel)
    if cutoff_time is not None:
        eval_bars = [b for b in closed if int(b.timestamp.timestamp()) <= int(cutoff_time)]
        if len(eval_bars) < 40:
            eval_bars = closed
        eval_live = float(live_price) if (live_price is not None and live_price > 0) else float(eval_bars[-1].close)
        # Causal kesim ayrı bir bar dizisi olduğu için taze cache kullanılır
        eval_cache: dict[tuple[int, bool], dict[str, Any]] = {}
    else:
        eval_bars = closed
        eval_live = float(live_price) if (live_price is not None and live_price > 0) else float(closed[-1].close)
        eval_cache = smc_cache if smc_cache is not None else {}

    eval_ctx = StrategyContext(
        symbol=symbol,
        timeframe=timeframe,
        bars=eval_bars,
        live_price=eval_live,
        tp_r_multiple=tp_r_multiple,
        params=eff_params,
        smc_cache=eval_cache,
    )
    decision = strategy.evaluate(eval_ctx)
    overlays = strategy.build_overlays(eval_ctx, decision)

    # 2. Geçmiş işlem penceresinde sürekli indikatör çizgilerini (200MA/5MA/HTF) tüm pencereye uzat
    if cutoff_time is not None and len(closed) > len(eval_bars):
        full_ctx = StrategyContext(
            symbol=symbol,
            timeframe=timeframe,
            bars=closed,
            live_price=float(closed[-1].close),
            tp_r_multiple=tp_r_multiple,
            params=eff_params,
            smc_cache={},
        )
        full_dec = strategy.evaluate(full_ctx)
        full_ov = strategy.build_overlays(full_ctx, full_dec)
        if full_ov.get("indicator_lines"):
            overlays["indicator_lines"] = full_ov["indicator_lines"]
        if full_ov.get("swings") and not overlays.get("swings"):
            overlays["swings"] = full_ov["swings"]

    # 3. Görünür pencere başlangıcına göre temiz kırpma (ısınma mumları grafiği taşırmasın)
    if visible_start_time is not None:
        overlays["indicator_lines"] = _trim_indicator_lines(
            overlays.get("indicator_lines") or [], visible_start_time
        )
        overlays["markers"] = _trim_markers(overlays.get("markers") or [], visible_start_time)
        if overlays.get("swings"):
            overlays["swings"] = [
                sw for sw in overlays["swings"] if int(sw.get("time", 0)) >= visible_start_time
            ]

    overlays["strategy_id"] = strategy.id
    return decision, overlays
