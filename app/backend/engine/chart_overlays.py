"""Tek Kaynaklı Strateji Grafik Gösterge Hattı (Single Source of Truth).

Canlı Kokpit (/market/live-view), Sinyaller Sayfası (/signals/cockpit),
Backtest son pencere (BacktestEngine.run), Backtest geçmiş işlem penceresi
(/backtest/bars-window) ve AI Dossier (/dossier) aynı `build_strategy_chart_bundle`
ve `build_cockpit_multi_decisions` fonksiyonlarından beslenir.

Bu sayede bir stratejinin gösterge veya görsel stil yönergesinde yapılan her
düzeltme ya da yenilik aynı anda Canlı Kokpite, Sinyaller sayfasına ve Backtest'e yansır.
"""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from app.backend.common.types import OHLCVBar, StrategyDecision
from app.backend.engine.smc_causal import closed_only_bars
from app.backend.strategies.base import BaseStrategy, StrategyContext, empty_overlays

if TYPE_CHECKING:
    from app.backend.engine.settings_service import StrategySettingsService
    from app.backend.providers.router import MarketDataRouter
    from app.backend.strategies.registry import StrategyRegistry

TF_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

_WINDOW_CACHE_LOCK = threading.Lock()
_WINDOW_BARS_CACHE: OrderedDict[tuple[str, str, int, int], tuple[list[OHLCVBar], str]] = OrderedDict()
_WINDOW_CACHE_MAX = 32


_LAYER_KEY_TO_FIELD: dict[str, str] = {
    "fvg": "fvgs",
    "ob": "obs",
    "bos": "bos_choch",
    "liquidity": "liquidity",
    "swings": "swings",
    "indicators": "indicator_lines",
    "markers": "markers",
}


def stitch_archive_prefix_safe(
    live_bars: list[OHLCVBar],
    arch_bars: list[OHLCVBar],
    *,
    timeframe: str,
    target_limit: int | None = None,
) -> tuple[list[OHLCVBar], bool]:
    """
    Canlı mumlar yetersiz olduğunda yerel arşiv ön-ekini güvenli biçimde birleştirir.
    Arşiv sonu ile canlı başlangıcı arasında normal hafta sonu/tatil sınırını aşan
    (intraday > 76 saat, 1D > 10 gün) kopukluk varsa sahte fiyat uçurumu oluşturmamak
    için dikiş yapmaz ve canlı mumları olduğu gibi döndürür.
    """
    if not arch_bars:
        return list(live_bars), False
    if not live_bars:
        sliced = arch_bars[-target_limit:] if target_limit else list(arch_bars)
        return sliced, True

    tf_sec = TF_SECONDS.get(timeframe.lower(), 900)
    max_gap_sec = 86400 * 10 if tf_sec >= 86400 else 3600 * 76
    first_live_ts = int(live_bars[0].timestamp.timestamp())
    prefix = [b for b in arch_bars if int(b.timestamp.timestamp()) < first_live_ts]
    if not prefix:
        sliced = live_bars[-target_limit:] if target_limit else list(live_bars)
        return sliced, False

    last_arch_ts = int(prefix[-1].timestamp.timestamp())
    if (first_live_ts - last_arch_ts) > max_gap_sec:
        sliced = live_bars[-target_limit:] if target_limit else list(live_bars)
        return sliced, False

    merged = _merge_sorted_bars([prefix, live_bars])
    if target_limit:
        merged = merged[-target_limit:]
    return merged, True


def _sync_layers_meta_counts(overlays: dict[str, Any]) -> None:
    """Kırpma sonrası `layers_meta[].count` değerlerini gerçek nihai dizi uzunluklarıyla eşitler."""
    meta = overlays.get("layers_meta")
    if not isinstance(meta, list):
        return
    for item in meta:
        if not isinstance(item, dict):
            continue
        field = _LAYER_KEY_TO_FIELD.get(str(item.get("key", "")))
        if field is not None:
            seq = overlays.get(field)
            item["count"] = len(seq) if isinstance(seq, list) else 0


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


def filter_closed_htf_bars(
    htf_bars: dict[str, list[OHLCVBar]] | None,
    *,
    ltf_timeframe: str,
    eval_bars: list[OHLCVBar],
) -> dict[str, list[OHLCVBar]]:
    """
    Sıfır look-ahead HTF hizalama filtresi:
    Bir HTF mumunun kapanış zamanı (`open_ts + htf_sec`) en son kapanmış LTF
    mumunun kapanış zamanından (`last_ltf_open + ltf_sec`) büyükse o HTF mumu
    henüz kapanmamış sayılır ve dışlanır.
    """
    if not htf_bars or not eval_bars:
        return {}
    ltf_sec = TF_SECONDS.get(ltf_timeframe.lower(), 300)
    eval_close_ep = int(eval_bars[-1].timestamp.timestamp()) + ltf_sec
    filtered: dict[str, list[OHLCVBar]] = {}
    for htf_tf, seq in htf_bars.items():
        htf_l = str(htf_tf).lower()
        htf_sec = TF_SECONDS.get(htf_l, 3600)
        closed_seq = [
            b
            for b in closed_only_bars(seq)
            if int(b.timestamp.timestamp()) + htf_sec <= eval_close_ep
        ]
        if closed_seq:
            filtered[htf_l] = closed_seq
    return filtered


def _strategy_required_htf(
    strat: BaseStrategy,
    params: dict[str, Any],
    ltf_timeframe: str | None = None,
) -> list[str]:
    """Özel (1 parametreli) ve yerleşik (ltf_timeframe destekli) stratejilerle uyumlu HTF sorgusu."""
    try:
        return list(strat.required_htf_timeframes(params, ltf_timeframe=ltf_timeframe))
    except TypeError:
        return list(strat.required_htf_timeframes(params))


async def load_htf_bars_for_strategies(
    router: "MarketDataRouter",
    *,
    symbol: str,
    strategies_with_params: list[tuple[BaseStrategy, dict[str, Any]]],
    ltf_timeframe: str | None = None,
    is_live: bool = True,
    anchor_start_epoch: int | None = None,
    anchor_end_epoch: int | None = None,
    min_bars: int = 240,
) -> dict[str, list[OHLCVBar]]:
    """
    Aktif veya seçili MTF stratejilerin istediği üst zaman dilimi mumlarını
    (`required_htf_timeframes`) paralel olarak yükler.
    """
    needed: set[str] = set()
    for strat, s_params in strategies_with_params:
        for htf in _strategy_required_htf(strat, s_params, ltf_timeframe=ltf_timeframe):
            htf_l = str(htf).lower()
            if htf_l in TF_SECONDS:
                needed.add(htf_l)

    if not needed:
        return {}

    async def _fetch_one(htf_l: str) -> tuple[str, list[OHLCVBar]]:
        htf_sec = TF_SECONDS[htf_l]
        target_bars = max(
            min_bars,
            650 if htf_l == "15m" else 450 if htf_l == "1h" else 300,
        )
        if is_live:
            bars, _ = await router.get_bars(
                symbol,
                timeframe=htf_l,
                limit=min(target_bars, 500),
                closed_only=True,
                cache_ttl_seconds=10.0,
            )
            if len(bars) < target_bars:
                try:
                    arch_bars = await router.archive.load_recent_bars(
                        symbol,
                        timeframe=htf_l,
                        count=target_bars,
                    )
                    if arch_bars:
                        bars, _ = stitch_archive_prefix_safe(
                            bars,
                            arch_bars,
                            timeframe=htf_l,
                            target_limit=target_bars,
                        )
                except Exception:
                    pass
            return htf_l, closed_only_bars(bars)

        now_dt = datetime.now(timezone.utc)
        end_ep = anchor_end_epoch or int(now_dt.timestamp())
        start_ep = anchor_start_epoch or end_ep
        q_start = (
            datetime.fromtimestamp(start_ep, tz=timezone.utc)
            - timedelta(seconds=htf_sec * target_bars)
            - timedelta(days=10)
        )
        q_end = min(
            now_dt,
            datetime.fromtimestamp(end_ep, tz=timezone.utc) + timedelta(seconds=htf_sec * 16),
        )
        arch_bars: list[OHLCVBar] = []
        if router.archive.get_status(symbol)["ready"]:
            try:
                arch_bars, _ = await router.archive.load_bars(
                    symbol=symbol,
                    timeframe=htf_l,
                    start_date=q_start,
                    end_date=q_end,
                    auto_sync=False,
                    stitch_live=True,
                    session_align="ny_close",
                )
            except Exception:
                arch_bars = []
        live_bars: list[OHLCVBar] = []
        if not arch_bars or (q_end >= now_dt - timedelta(days=3)):
            try:
                recent, _ = await router.get_bars(
                    symbol,
                    timeframe=htf_l,
                    limit=320,
                    closed_only=True,
                    cache_ttl_seconds=12.0,
                )
                q_s_ep = int(q_start.timestamp())
                q_e_ep = int(q_end.timestamp())
                live_bars = [
                    b for b in recent if q_s_ep <= int(b.timestamp.timestamp()) <= q_e_ep
                ] or (list(recent) if not arch_bars else [])
            except Exception:
                live_bars = []
        return htf_l, closed_only_bars(_merge_sorted_bars([arch_bars, live_bars]))

    results = await asyncio.gather(*(_fetch_one(h) for h in sorted(needed)), return_exceptions=True)
    out: dict[str, list[OHLCVBar]] = {}
    for res in results:
        if isinstance(res, Exception):
            continue
        htf_k, b_list = res
        if b_list:
            out[htf_k] = b_list
    return out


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
    htf_bars: dict[str, list[OHLCVBar]] | None = None,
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

    causal_htf = filter_closed_htf_bars(htf_bars, ltf_timeframe=timeframe, eval_bars=eval_bars)
    eval_ctx = StrategyContext(
        symbol=symbol,
        timeframe=timeframe,
        bars=eval_bars,
        live_price=eval_live,
        tp_r_multiple=tp_r_multiple,
        params=eff_params,
        smc_cache=eval_cache,
        htf_bars=causal_htf,
    )
    decision = strategy.evaluate(eval_ctx)
    overlays = strategy.build_overlays(eval_ctx, decision)

    # 2. Geçmiş işlem penceresinde sürekli indikatör çizgilerini (200MA/5MA/HTF) tüm pencereye uzat
    if cutoff_time is not None and len(closed) > len(eval_bars):
        full_htf = filter_closed_htf_bars(htf_bars, ltf_timeframe=timeframe, eval_bars=closed)
        full_ctx = StrategyContext(
            symbol=symbol,
            timeframe=timeframe,
            bars=closed,
            live_price=float(closed[-1].close),
            tp_r_multiple=tp_r_multiple,
            params=eff_params,
            smc_cache={},
            htf_bars=full_htf,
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
        if overlays.get("liquidity"):
            overlays["liquidity"] = [
                lq for lq in overlays["liquidity"] if int(lq.get("end_time", 0)) >= visible_start_time
            ]
        if overlays.get("bos_choch"):
            overlays["bos_choch"] = [
                bc for bc in overlays["bos_choch"] if int(bc.get("end_time", 0)) >= visible_start_time
            ]

    _sync_layers_meta_counts(overlays)
    overlays["strategy_id"] = strategy.id
    return decision, overlays


def _evaluate_all_strategies_sync(
    registry: "StrategyRegistry",
    *,
    eval_ids: list[str],
    selected_strategy_id: str | None,
    symbol: str,
    timeframe: str,
    bars: list[OHLCVBar],
    live_price: float | None,
    tp_r_multiple: float,
    saved_params: dict[str, dict[str, Any]],
    cutoff_time: int | None = None,
    visible_start_time: int | None = None,
    htf_bars: dict[str, list[OHLCVBar]] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any]]:
    """
    Seçili strateji için tam `build_strategy_chart_bundle` overlay + karar paketini,
    diğer aktif stratejiler için ise aynı mum ve `cutoff_time` anındaki kararları (`all_decisions`)
    paylaşımlı `smc_cache` ile tek geçişte üretir.
    """
    closed = closed_only_bars(bars)
    overlays: dict[str, Any] = empty_overlays(selected_strategy_id)
    decision_payload: dict[str, Any] | None = None
    all_decisions: list[dict[str, Any]] = []

    if not closed:
        return None, [], overlays

    if cutoff_time is not None:
        eval_bars = [b for b in closed if int(b.timestamp.timestamp()) <= int(cutoff_time)]
        if len(eval_bars) < 40:
            eval_bars = closed
        eval_live = (
            float(live_price)
            if (live_price is not None and live_price > 0)
            else float(eval_bars[-1].close)
        )
    else:
        eval_bars = closed
        eval_live = (
            float(live_price)
            if (live_price is not None and live_price > 0)
            else float(closed[-1].close)
        )

    shared_cache: dict[tuple[int, bool], dict[str, Any]] = {}
    causal_htf = filter_closed_htf_bars(htf_bars, ltf_timeframe=timeframe, eval_bars=eval_bars)

    for sid in eval_ids:
        strat = registry.get(sid)
        if strat is None:
            continue
        s_params = saved_params.get(strat.id, {})
        if strat.id == selected_strategy_id:
            dec, overlays = build_strategy_chart_bundle(
                strat,
                symbol=symbol,
                timeframe=timeframe,
                bars=closed,
                live_price=eval_live,
                tp_r_multiple=tp_r_multiple,
                params=s_params,
                smc_cache=shared_cache if cutoff_time is None else None,
                cutoff_time=cutoff_time,
                visible_start_time=visible_start_time,
                htf_bars=htf_bars,
            )
            if dec is None:
                continue
        else:
            s_ctx = StrategyContext(
                symbol=symbol,
                timeframe=timeframe,
                bars=eval_bars,
                live_price=eval_live,
                tp_r_multiple=tp_r_multiple,
                params=s_params,
                smc_cache=shared_cache,
                htf_bars=causal_htf,
            )
            dec = strat.evaluate(s_ctx)

        dumped = dec.model_dump(mode="json")
        dumped.pop("overlays", None)
        all_decisions.append(dumped)
        if strat.id == selected_strategy_id:
            decision_payload = dumped

    return decision_payload, all_decisions, overlays


async def build_cockpit_multi_decisions(
    registry: "StrategyRegistry",
    settings: "StrategySettingsService",
    *,
    symbol: str,
    timeframe: str,
    bars: list[OHLCVBar],
    strategy_id: str | None = None,
    live_price: float | None = None,
    tp_r_multiple: float = 2.0,
    cutoff_time: int | None = None,
    visible_start_time: int | None = None,
    router: "MarketDataRouter | None" = None,
    is_live: bool = True,
    htf_bars: dict[str, list[OHLCVBar]] | None = None,
) -> tuple[str | None, dict[str, Any] | None, list[dict[str, Any]], dict[str, Any]]:
    """
    Canlı Kokpit (/market/live-view) ve Sinyaller Sayfası (/signals/cockpit) ortak çoklu-strateji üreticisi.
    """
    active_ids = settings.get_active_strategy_ids() or registry.ids()
    strat_id = (
        strategy_id
        if (strategy_id and registry.get(strategy_id))
        else (active_ids[0] if active_ids else None)
    )
    eval_ids = list(active_ids)
    if strat_id and strat_id not in eval_ids:
        eval_ids.append(strat_id)
    saved_params = settings.get_all_effective_params()

    eff_htf_bars = dict(htf_bars or {})
    if router is not None and not eff_htf_bars:
        strats_params = [
            (s, saved_params.get(s.id, {}))
            for sid in eval_ids
            if (s := registry.get(sid)) is not None
        ]
        anchor_start = int(bars[0].timestamp.timestamp()) if bars else None
        anchor_end = cutoff_time or (int(bars[-1].timestamp.timestamp()) if bars else None)
        eff_htf_bars = await load_htf_bars_for_strategies(
            router,
            symbol=symbol,
            strategies_with_params=strats_params,
            ltf_timeframe=timeframe,
            is_live=is_live,
            anchor_start_epoch=anchor_start,
            anchor_end_epoch=anchor_end,
        )

    decision_payload, all_decisions, overlays = await asyncio.to_thread(
        _evaluate_all_strategies_sync,
        registry,
        eval_ids=eval_ids,
        selected_strategy_id=strat_id,
        symbol=symbol,
        timeframe=timeframe,
        bars=bars,
        live_price=live_price,
        tp_r_multiple=tp_r_multiple,
        saved_params=saved_params,
        cutoff_time=cutoff_time,
        visible_start_time=visible_start_time,
        htf_bars=eff_htf_bars or None,
    )
    return strat_id, decision_payload, all_decisions, overlays


def _merge_sorted_bars(bar_lists: list[list[OHLCVBar]]) -> list[OHLCVBar]:
    by_ts: dict[int, OHLCVBar] = {}
    for seq in bar_lists:
        for b in seq:
            by_ts[int(b.timestamp.timestamp())] = b
    return [by_ts[k] for k in sorted(by_ts.keys())]


def _bisect_bar_index(bars: list[OHLCVBar], target_epoch: int) -> int:
    """`bars[idx].timestamp <= target_epoch` koşulunu sağlayan en büyük mum indeksini döndürür."""
    if not bars:
        return 0
    lo = 0
    hi = len(bars) - 1
    if int(bars[0].timestamp.timestamp()) >= target_epoch:
        return 0
    while lo < hi:
        mid = (lo + hi + 1) >> 1
        if int(bars[mid].timestamp.timestamp()) <= target_epoch:
            lo = mid
        else:
            hi = mid - 1
    return lo


async def load_cockpit_window_bars(
    router: "MarketDataRouter",
    *,
    symbol: str,
    timeframe: str,
    entry_epoch: int,
    exit_epoch: int | None = None,
    is_live: bool = False,
    bars_before: int = 55,
    bars_after: int = 55,
    warmup_bars: int = 220,
) -> tuple[list[OHLCVBar], list[OHLCVBar], str]:
    """
    Sinyaller sayfası ve tarihsel işlem incelemeleri için hibrit (Canlı + 4Y Parquet Arşiv)
    ve RAM LRU önbellekli ortak mum penceresi yükleyicisi.

    Hisse senetleri (AAPL, THYAO.IS vb. gece/hafta sonu seans boşlukları) ve Forex hafta sonu
    boşluklarında mum sayısının kesilmemesi için takvim aralığını geniş sorgular ve gerçek
    mum dizisi indeksiyle (`[entry_idx - bars_before .. end_idx + bars_after]`) dilimler.

    Döndürür: `(bars_padded_for_eval, visible_bars_for_chart, used_source)`
    """
    tf = timeframe.lower()
    tf_sec = TF_SECONDS.get(tf, 900)
    anchor_end = max(entry_epoch, exit_epoch or entry_epoch)

    # Hisse seansları (~6.5s/gün, 5 gün/hafta -> ~5.2x takvim çarpanı) + tatil/hafta sonu tamponu
    cal_mult = 6 if tf_sec <= 14400 else 2
    cal_pad_days = timedelta(days=6)
    query_start_dt = (
        datetime.fromtimestamp(entry_epoch, tz=timezone.utc)
        - timedelta(seconds=tf_sec * (bars_before + warmup_bars) * cal_mult)
        - cal_pad_days
    )

    if is_live:
        live_bars, used_source = await router.get_bars(
            symbol,
            timeframe=tf,
            limit=700,
            closed_only=False,
            cache_ttl_seconds=6.0,
        )
        e_idx_live = _bisect_bar_index(live_bars, entry_epoch) if live_bars else 0
        need_prefix = not live_bars or e_idx_live < (bars_before + warmup_bars)
        if need_prefix and router.archive.get_status(symbol)["ready"]:
            try:
                arch_bars, _ = await router.archive.load_bars(
                    symbol,
                    timeframe=tf,
                    start_date=query_start_dt,
                    end_date=datetime.now(timezone.utc),
                    auto_sync=False,
                    stitch_live=False,
                )
                if arch_bars:
                    live_bars, stitched = stitch_archive_prefix_safe(
                        live_bars,
                        arch_bars,
                        timeframe=tf,
                    )
                    if stitched:
                        used_source = f"archive+{used_source}"
            except Exception:
                pass

        if not live_bars:
            return [], [], used_source

        entry_idx = _bisect_bar_index(live_bars, entry_epoch)
        eval_start = max(0, entry_idx - bars_before - warmup_bars)
        vis_start = max(0, entry_idx - bars_before)
        return live_bars[eval_start:], live_bars[vis_start:], used_source

    # Geçmiş (kapanmış işlem veya sonuçlanmış sinyal) penceresi
    now_dt = datetime.now(timezone.utc)
    now_ep = int(now_dt.timestamp())
    query_end_dt = min(
        now_dt,
        datetime.fromtimestamp(anchor_end, tz=timezone.utc)
        + timedelta(seconds=tf_sec * bars_after * cal_mult)
        + cal_pad_days,
    )
    # Sinyal/işlem sonrası henüz 50+ mum oluşmaya devam ediyorsa (yakın tarihli kayıt) cache'i sabit dondurma
    is_fully_historical = (int(query_end_dt.timestamp()) < now_ep - tf_sec * 2)
    cache_key = (
        symbol,
        tf,
        (entry_epoch // tf_sec) * tf_sec,
        (anchor_end // tf_sec) * tf_sec,
    )
    if is_fully_historical:
        with _WINDOW_CACHE_LOCK:
            cached = _WINDOW_BARS_CACHE.get(cache_key)
            if cached is not None:
                _WINDOW_BARS_CACHE.move_to_end(cache_key)
                merged_cached, src_cached = cached
                e_idx = _bisect_bar_index(merged_cached, entry_epoch)
                x_idx = max(e_idx, _bisect_bar_index(merged_cached, anchor_end))
                ev_s = max(0, e_idx - bars_before - warmup_bars)
                vs_s = max(0, e_idx - bars_before)
                vs_e = min(len(merged_cached), x_idx + bars_after + 1)
                return merged_cached[ev_s:vs_e], merged_cached[vs_s:vs_e], src_cached

    arch_bars: list[OHLCVBar] = []
    sources: list[str] = []
    if router.archive.get_status(symbol)["ready"]:
        try:
            arch_bars, _ = await router.archive.load_bars(
                symbol=symbol,
                timeframe=tf,
                start_date=query_start_dt,
                end_date=query_end_dt,
                auto_sync=False,
                stitch_live=True,
                session_align="ny_close",
            )
            if arch_bars:
                sources.append("archive")
        except Exception:
            arch_bars = []

    # Yakın tarihli işlemler veya Yahoo hisse / test sembolleri için canlı barları kesmeden birleştir
    need_live = True
    if arch_bars:
        arch_end_idx = _bisect_bar_index(arch_bars, anchor_end)
        if (len(arch_bars) - 1 - arch_end_idx) >= bars_after:
            need_live = False

    live_subset: list[OHLCVBar] = []
    if need_live:
        try:
            recent_bars, live_src = await router.get_bars(
                symbol,
                timeframe=tf,
                limit=700,
                closed_only=False,
                cache_ttl_seconds=12.0,
            )
            q_start_ep = int(query_start_dt.timestamp())
            q_end_ep = int(query_end_dt.timestamp())
            live_subset = [
                b
                for b in recent_bars
                if q_start_ep <= int(b.timestamp.timestamp()) <= q_end_ep
            ]
            if not live_subset and not arch_bars and recent_bars:
                live_subset = list(recent_bars)
            if live_subset and live_src not in sources:
                sources.append(live_src)
        except Exception:
            live_subset = []

    if live_subset and arch_bars and entry_epoch >= int(live_subset[0].timestamp.timestamp()):
        merged, stitched = stitch_archive_prefix_safe(live_subset, arch_bars, timeframe=tf)
        if not stitched:
            sources = [s for s in sources if s != "archive"]
    else:
        merged = _merge_sorted_bars([arch_bars, live_subset])
    used_source = "+".join(sources) if sources else "archive"

    if not merged:
        return [], [], used_source

    entry_idx = _bisect_bar_index(merged, entry_epoch)
    end_idx = max(entry_idx, _bisect_bar_index(merged, anchor_end))
    eval_start = max(0, entry_idx - bars_before - warmup_bars)
    vis_start = max(0, entry_idx - bars_before)
    vis_end = min(len(merged), end_idx + bars_after + 1)

    if is_fully_historical and (len(merged) - 1 - end_idx) >= bars_after:
        with _WINDOW_CACHE_LOCK:
            _WINDOW_BARS_CACHE[cache_key] = (merged[eval_start:vis_end], used_source)
            if len(_WINDOW_BARS_CACHE) > _WINDOW_CACHE_MAX:
                _WINDOW_BARS_CACHE.popitem(last=False)

    return merged[eval_start:vis_end], merged[vis_start:vis_end], used_source

