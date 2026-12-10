"""4 Yıllık Sıfır Look-Ahead Bar-by-Bar Backtest ve Çoklu Strateji Karşılaştırma Motoru.

Performans & Doğruluk Mimarisi:
- Yerleşik 3 SMC stratejisi (bos_fvg_retest, ob_liquidity_sweep, sweep_choch_reversal)
  için O(N) causal (confirmed_idx <= i, mitigated_idx > i maskeli) değerlendirici:
  4 yıllık 25.000+ saatlik veya 95.000+ 15 dakikalık mumda saniyeler içinde sıfır look-ahead sonuç.
- Kullanıcının sonradan ekleyeceği tüm özel BaseStrategy eklentileri için otomatik olarak
  kayan pencereli standart evaluate(ctx) yolu çalışır (tam modülerlik).
- Canlı otopilot ile aynı takvim kalkanı, aynı PnL ve risk_based_lot muhasebesini kullanır.
"""

from __future__ import annotations

import asyncio
import bisect
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from app.backend.common.instruments import (
    calculate_trade_metrics,
    infer_instrument_spec,
    normalize_symbol,
    risk_based_lot,
)
from app.backend.common.market_calendar import calendar_block
from app.backend.common.market_context import detect_session, estimate_spread_pips
from app.backend.common.types import BacktestRequest, Direction, OHLCVBar
from app.backend.engine.news_calendar import EconomicCalendarService
from app.backend.engine.settings_service import StrategySettingsService
from app.backend.engine.smc_causal import (
    build_smc_confluence_overlay_lines,
    calculate_atr,
    closed_only_bars,
    compute_smc_overlays,
    compute_smc_previous_hl,
    is_in_smc_session_utc,
)
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.base import BaseStrategy, StrategyContext
from app.backend.strategies.bos_fvg_retest import BosFvgParams
from app.backend.strategies.ob_liquidity import ObLiquidityParams
from app.backend.strategies.registry import StrategyRegistry
from app.backend.strategies.rsi2_ma200 import (
    Rsi2Ma200Params,
    build_ma_overlay_lines,
    compute_sma_array,
    compute_wilder_rsi_array,
)
from app.backend.strategies.sinyalci_mumcu_sweep_choch import (
    SinyalciMumcuSweepParams,
    _is_swing_broken_before as _sm_is_swing_broken_before,
    sm_detect_sweeps,
    sm_find_leg_fvg,
    sm_swings,
)
from app.backend.strategies.smc_full_suite import SmcFullSuiteParams, _select_poi
from app.backend.strategies.sweep_choch import SweepChochParams, _detect_sweeps, _detect_swings


class _CausalPrecomputeCache:
    """Aynı backtest koşusunda birden fazla stratejinin paylaştığı causal SMC verisi."""

    def __init__(self, bars: list[OHLCVBar]) -> None:
        self.bars = bars
        self.atr = calculate_atr(bars, period=14)
        self._bundles: dict[tuple[int, bool], dict[str, Any]] = {}

    def bundle(self, swing_length: int, join_consecutive_fvg: bool = False) -> dict[str, Any]:
        key = (swing_length, join_consecutive_fvg)
        if key not in self._bundles:
            self._bundles[key] = compute_smc_overlays(
                self.bars,
                swing_length=swing_length,
                join_consecutive_fvg=join_consecutive_fvg,
                max_zones=24,
            )
        return self._bundles[key]


def _make_causal_signal_fn(
    strategy: BaseStrategy,
    bars: list[OHLCVBar],
    req: BacktestRequest,
    params: dict[str, Any],
    cache: _CausalPrecomputeCache,
    timeframe: str | None = None,
):
    """
    Her bar i için yalnızca i anında gerçekten bilinebilen (confirmed_idx <= i,
    mitigated_idx > i) verilerle (Direction, sl, zone_key, reason) | None döndüren
    hızlı causal sinyal fonksiyonu üretir.
    """
    n = len(bars)
    sym = normalize_symbol(req.symbol)
    eff_tf = (timeframe or req.timeframe).lower()
    atr = cache.atr

    if strategy.id == "bos_fvg_retest":
        p = BosFvgParams.model_validate(params)
        bundle = cache.bundle(p.swing_length)

        all_bos = sorted(bundle.get("all_bos_choch") or [], key=lambda x: x["broken_index"])
        bos_brk_indices = [b["broken_index"] for b in all_bos]

        all_fvgs = sorted(bundle.get("all_fvgs") or [], key=lambda x: x["confirmed_index"])
        fvg_conf_indices = [f["confirmed_index"] for f in all_fvgs]

        def eval_bos_fvg(i: int):
            if i < max(40, p.swing_length * 2 + 10):
                return None
            # 1. broken_index <= i olan en son BOS/CHoCH
            pos = bisect.bisect_right(bos_brk_indices, i) - 1
            if pos < 0:
                return None
            latest_bos = all_bos[pos]
            if (i - latest_bos["broken_index"]) > p.bos_lookback_bars:
                return None

            bias_str = latest_bos["direction"]
            bias_dir = Direction.BUY if bias_str == "bullish" else Direction.SELL
            atr_now = atr[i]
            live = bars[i].close

            # 2. confirmed_index <= i ve i anında henüz dolmamış (mitigated_index is None or > i) en güncel FVG
            f_pos = bisect.bisect_right(fvg_conf_indices, i) - 1
            chosen = None
            while f_pos >= 0:
                f = all_fvgs[f_pos]
                if (i - f["index"]) > (p.bos_lookback_bars + 10):
                    break
                mit_idx = f["mitigated_index"]
                is_mitigated_by_i = mit_idx is not None and mit_idx <= i
                if (
                    f["direction"] == bias_str
                    and not is_mitigated_by_i
                    and (atr_now <= 0 or (f["top"] - f["bottom"]) >= p.fvg_min_gap_atr * atr_now)
                ):
                    chosen = f
                    break
                f_pos -= 1

            if chosen is None:
                return None

            pad = p.zone_pad_atr * atr_now
            z_top = float(chosen["top"])
            z_bot = float(chosen["bottom"])
            if not ((z_bot - pad) <= live <= (z_top + pad)):
                return None

            buf = p.sl_buffer_atr * atr_now
            sl = (z_bot - buf) if bias_dir == Direction.BUY else (z_top + buf)
            risk_dist = abs(live - sl)
            r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
            if not (risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr):
                return None

            zkey = f"{sym}|{strategy.id}|{bias_dir.value}|{chosen['start_time']}|{round(z_top,5)}|{round(z_bot,5)}"
            return (bias_dir, sl, zkey, f"{latest_bos['label']} sonrası FVG retest")

        return eval_bos_fvg, None

    if strategy.id == "ob_liquidity_sweep":
        p = ObLiquidityParams.model_validate(params)
        # %100 sıfır look-ahead & survivorship-bias'sız kronolojik OB tespiti:
        # Bir OB ancak onaylı swing'in kapanışla kırıldığı bar (confirmed_index) anında doğar
        # ve sonradan kırılsa bile geçmişten SİLİNMEZ (yalnızca mitigated_index kaydedilir).
        swings = _detect_swings(bars, p.swing_length)
        swings_by_conf: dict[int, list[Any]] = {}
        for s in swings:
            swings_by_conf.setdefault(s.confirmed_idx, []).append(s)

        last_sh = None
        last_sl = None
        sh_broken = False
        sl_broken = False
        active_obs: list[dict[str, Any]] = []
        obs_by_confirm: dict[int, list[dict[str, Any]]] = {}

        for idx_b in range(n):
            for s in swings_by_conf.get(idx_b, []):
                if s.kind == "H":
                    last_sh = s
                    sh_broken = False
                else:
                    last_sl = s
                    sl_broken = False

            b = bars[idx_b]
            # Mevcut aktif OB'lerin mitigasyon (far-edge) kontrolü
            still_open: list[dict[str, Any]] = []
            for ob in active_obs:
                if ob["direction"] == "bullish" and b.low < ob["bottom"]:
                    ob["mitigated_index"] = idx_b
                    continue
                if ob["direction"] == "bearish" and b.high > ob["top"]:
                    ob["mitigated_index"] = idx_b
                    continue
                still_open.append(ob)
            active_obs = still_open

            # Bullish OB: onaylı swing high kapanışla kırıldığında doğar
            if last_sh is not None and not sh_broken and b.close > last_sh.price:
                sh_broken = True
                seg_start = last_sh.idx + 1
                if idx_b > seg_start:
                    ob_i = min(range(seg_start, idx_b), key=lambda k: bars[k].low)
                else:
                    ob_i = max(0, idx_b - 1)
                ob_item = {
                    "index": ob_i,
                    "confirmed_index": idx_b,
                    "start_time": int(bars[ob_i].timestamp.timestamp()),
                    "direction": "bullish",
                    "top": float(bars[ob_i].high),
                    "bottom": float(bars[ob_i].low),
                    "mitigated_index": None,
                    "label": "OB+",
                }
                active_obs.append(ob_item)
                obs_by_confirm.setdefault(idx_b, []).append(ob_item)

            # Bearish OB: onaylı swing low kapanışla kırıldığında doğar
            if last_sl is not None and not sl_broken and b.close < last_sl.price:
                sl_broken = True
                seg_start = last_sl.idx + 1
                if idx_b > seg_start:
                    ob_i = max(range(seg_start, idx_b), key=lambda k: bars[k].high)
                else:
                    ob_i = max(0, idx_b - 1)
                ob_item = {
                    "index": ob_i,
                    "confirmed_index": idx_b,
                    "start_time": int(bars[ob_i].timestamp.timestamp()),
                    "direction": "bearish",
                    "top": float(bars[ob_i].high),
                    "bottom": float(bars[ob_i].low),
                    "mitigated_index": None,
                    "label": "OB-",
                }
                active_obs.append(ob_item)
                obs_by_confirm.setdefault(idx_b, []).append(ob_item)

        all_obs_sorted = sorted(
            (item for grp in obs_by_confirm.values() for item in grp),
            key=lambda x: x["confirmed_index"],
        )
        ob_conf_indices = [o["confirmed_index"] for o in all_obs_sorted]
        sweeps = _detect_sweeps(bars, swings, p.ob_max_age_bars)
        sweep_indices = [sw.idx for sw in sweeps]

        def eval_ob_liq(i: int):
            if i < max(40, p.swing_length * 2 + 10):
                return None
            atr_now = atr[i]
            live = bars[i].close
            pad = p.zone_pad_atr * atr_now

            # i anında onaylı (confirmed_index < i) ve henüz kırılmamış OB'ye temas
            o_pos = bisect.bisect_left(ob_conf_indices, i) - 1
            chosen = None
            while o_pos >= 0:
                ob = all_obs_sorted[o_pos]
                if (i - ob["confirmed_index"]) > p.ob_max_age_bars:
                    break
                mit_idx = ob["mitigated_index"]
                is_mit_by_i = mit_idx is not None and mit_idx <= i
                if not is_mit_by_i and (ob["bottom"] - pad) <= live <= (ob["top"] + pad):
                    chosen = ob
                    break
                o_pos -= 1

            if chosen is None:
                return None

            if p.require_liquidity:
                s_pos = bisect.bisect_right(sweep_indices, i) - 1
                if s_pos < 0 or (i - sweep_indices[s_pos]) > p.ob_max_age_bars:
                    return None

            bias_dir = Direction.BUY if chosen["direction"] == "bullish" else Direction.SELL
            z_top = float(chosen["top"])
            z_bot = float(chosen["bottom"])
            buf = p.sl_buffer_atr * atr_now
            sl = (z_bot - buf) if bias_dir == Direction.BUY else (z_top + buf)
            risk_dist = abs(live - sl)
            r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
            if not (risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr):
                return None

            zkey = f"{sym}|{strategy.id}|{bias_dir.value}|{chosen['start_time']}|{round(z_top,5)}|{round(z_bot,5)}"
            return (bias_dir, sl, zkey, f"{chosen['label']} teması")

        return eval_ob_liq, None

    if strategy.id == "sweep_choch_reversal":
        p = SweepChochParams.model_validate(params)
        swings = _detect_swings(bars, p.swing_k)
        sweeps = _detect_sweeps(bars, swings, p.sweep_lookback_bars)

        # Her sweep için tek seferde nedensel (kronolojik) CHoCH + bacak FVG eşle
        # (sadece ileriye değil, choch_idx anında kesinleşen kurulumlar!)
        setups_by_confirm: dict[int, list[dict[str, Any]]] = {}
        active_setups: list[dict[str, Any]] = []

        for swp in sweeps:
            opp_kind = "H" if swp.direction == Direction.BUY else "L"
            cand_swings = [s for s in swings if s.kind == opp_kind and swp.sw_idx < s.idx < swp.idx]
            if not cand_swings:
                continue

            choch_idx: int | None = None
            choch_level: float | None = None
            end_search = min(n - 1, swp.idx + p.choch_window_bars)
            for b_idx in range(swp.idx + 1, end_search + 1):
                for s in reversed(cand_swings):
                    if s.confirmed_idx >= b_idx:
                        continue
                    already_broken = any(
                        (bars[m].close > s.price if swp.direction == Direction.BUY else bars[m].close < s.price)
                        for m in range(s.confirmed_idx, b_idx)
                    )
                    if already_broken:
                        continue
                    if (swp.direction == Direction.BUY and bars[b_idx].close > s.price) or (
                        swp.direction == Direction.SELL and bars[b_idx].close < s.price
                    ):
                        choch_idx = b_idx
                        choch_level = s.price
                        break
                if choch_idx is not None:
                    break

            if choch_idx is None or choch_level is None:
                continue

            if swp.direction == Direction.BUY:
                sweep_ext = min(bars[m].low for m in range(swp.idx, choch_idx + 1))
            else:
                sweep_ext = max(bars[m].high for m in range(swp.idx, choch_idx + 1))

            atr_c = atr[choch_idx]
            leg_fvg: tuple[float, float] | None = None
            for k in range(choch_idx, max(swp.idx + 1, 1), -1):
                if k - 2 < 0:
                    break
                if swp.direction == Direction.BUY:
                    gap = bars[k].low - bars[k - 2].high
                    if gap > 0 and bars[k - 1].close > bars[k - 2].high and (atr_c <= 0 or gap >= p.fvg_min_gap_atr * atr_c):
                        leg_fvg = (bars[k].low, bars[k - 2].high)
                        break
                else:
                    gap = bars[k - 2].low - bars[k].high
                    if gap > 0 and bars[k - 1].close < bars[k - 2].low and (atr_c <= 0 or gap >= p.fvg_min_gap_atr * atr_c):
                        leg_fvg = (bars[k - 2].low, bars[k].high)
                        break

            item = {
                "swp": swp,
                "choch_idx": choch_idx,
                "choch_level": choch_level,
                "sweep_ext": sweep_ext,
                "leg_fvg": leg_fvg,
            }
            setups_by_confirm.setdefault(choch_idx, []).append(item)

        def eval_sweep_choch(i: int):
            if i < 40:
                return None
            # i anında onaylanan yeni kurulumları ekle
            if i in setups_by_confirm:
                active_setups.extend(setups_by_confirm[i])

            # Süresi dolmuş veya sweep_ext'i kapanışla bozulmuş kurulumları temizle
            live = bars[i].close
            atr_now = atr[i]
            kept: list[dict[str, Any]] = []
            for st in active_setups:
                swp = st["swp"]
                if (i - swp.idx) > p.max_setup_age_bars:
                    continue
                if swp.direction == Direction.BUY and live < st["sweep_ext"]:
                    continue
                if swp.direction == Direction.SELL and live > st["sweep_ext"]:
                    continue
                kept.append(st)
            active_setups[:] = kept

            # En yeni geçerli kurulumu değerlendir
            for st in reversed(active_setups):
                swp = st["swp"]
                if p.entry_mode == "confirm":
                    if st["choch_idx"] != i:
                        continue
                else:
                    if st["leg_fvg"] is None:
                        continue
                    z_top, z_bot = st["leg_fvg"]
                    if not (z_bot <= live <= z_top):
                        continue

                sl = (
                    st["sweep_ext"] - p.sl_buffer_atr * atr_now
                    if swp.direction == Direction.BUY
                    else st["sweep_ext"] + p.sl_buffer_atr * atr_now
                )
                risk_dist = abs(live - sl)
                r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
                if not (risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr):
                    continue

                swp_ts = int(bars[swp.idx].timestamp.timestamp())
                zkey = f"{sym}|{strategy.id}|{swp.direction.value}|{swp_ts}"
                return (swp.direction, sl, zkey, f"Sweep + CHoCH {swp.direction.value}")

            return None

        return eval_sweep_choch, None

    if strategy.id == "sinyalci_mumcu_sweep_choch":
        p = SinyalciMumcuSweepParams.model_validate(params)
        sm_atrs = atr if p.atr_period == 14 else calculate_atr(bars, period=p.atr_period)
        sw_list = sm_swings(bars, p.swing_k)
        sweeps = sm_detect_sweeps(bars, sw_list, p.sweep_lookback_bars)

        # Her sweep için Paket A CHoCH + zorunlu bacak FVG eşlemesi (yalnızca choch_idx anında görünür)
        setups_by_confirm: dict[int, list[dict[str, Any]]] = {}
        for swp_order, swp in enumerate(sweeps):
            want = swp.direction
            opp_kind = "H" if want == "BULL" else "L"
            max_b = min(n - 1, swp.idx + p.choch_window_bars)
            choch_idx: int | None = None
            choch_level: float | None = None

            for b_idx in range(swp.idx, max_b + 1):
                cands = [
                    s
                    for s in sw_list
                    if s.kind == opp_kind
                    and s.confirmed_idx < b_idx
                    and swp.sw_idx < s.idx < swp.idx
                    and not _sm_is_swing_broken_before(bars, s, b_idx, want)
                ]
                if not cands:
                    continue
                ref = cands[-1]
                if (want == "BULL" and bars[b_idx].close > ref.price) or (
                    want == "BEAR" and bars[b_idx].close < ref.price
                ):
                    choch_idx = b_idx
                    choch_level = ref.price
                    break

            if choch_idx is None or choch_level is None:
                continue

            fvg_info = sm_find_leg_fvg(bars, sm_atrs, swp.idx, choch_idx, want, p.fvg_min_gap_atr)
            if fvg_info is None:
                continue

            sweep_ext = (
                min(bars[j].low for j in range(swp.idx, choch_idx + 1))
                if want == "BULL"
                else max(bars[j].high for j in range(swp.idx, choch_idx + 1))
            )
            setups_by_confirm.setdefault(choch_idx, []).append(
                {
                    "order": swp_order,
                    "swp": swp,
                    "choch_idx": choch_idx,
                    "choch_level": choch_level,
                    "sweep_ext": sweep_ext,
                    "fvg_bottom": float(fvg_info[2]),
                    "fvg_top": float(fvg_info[3]),
                    "touched": False,
                }
            )

        active_setups: list[dict[str, Any]] = []

        def eval_sinyalci_mumcu_sweep(i: int):
            if i in setups_by_confirm:
                active_setups.extend(setups_by_confirm[i])
                active_setups.sort(key=lambda item: item["order"])

            bar_i = bars[i]
            live = bar_i.close
            kept: list[dict[str, Any]] = []
            for st in active_setups:
                swp = st["swp"]
                if (i - swp.idx) > p.max_setup_age_bars:
                    continue
                if i > st["choch_idx"]:
                    if swp.direction == "BULL" and live < st["sweep_ext"]:
                        continue
                    if swp.direction == "BEAR" and live > st["sweep_ext"]:
                        continue
                    if bar_i.low <= st["fvg_top"] and bar_i.high >= st["fvg_bottom"]:
                        st["touched"] = True
                kept.append(st)
            active_setups[:] = kept

            if i < p.min_bars - 1 or not active_setups:
                return None

            # sm_find_setup ile birebir: yalnız en yeni geçerli kurulum değerlendirilir
            st = active_setups[-1]
            swp = st["swp"]
            if p.entry_mode == "confirm":
                if st["choch_idx"] != i:
                    return None
            else:
                if st["touched"] or not (st["fvg_bottom"] <= live <= st["fvg_top"]):
                    return None

            atr_now = float(sm_atrs[i])
            if atr_now <= 0:
                return None
            sl = (
                st["sweep_ext"] - p.sl_buffer_atr * atr_now
                if swp.direction == "BULL"
                else st["sweep_ext"] + p.sl_buffer_atr * atr_now
            )
            r_dist = abs(live - sl)
            if r_dist < p.r_min_atr * atr_now or r_dist > p.r_max_atr * atr_now:
                return None

            direction = Direction.BUY if swp.direction == "BULL" else Direction.SELL
            swp_ts = int(swp.timestamp.timestamp())
            zkey = (
                f"{sym}|{strategy.id}|{direction.value}|{swp_ts}|"
                f"{round(st['fvg_top'], 5)}|{round(st['fvg_bottom'], 5)}"
            )
            return (direction, sl, zkey, f"Sweep+CHoCH {direction.value} ({p.entry_mode})")

        return eval_sinyalci_mumcu_sweep, None

    if strategy.id == "rsi2_ma200_dip":
        p = Rsi2Ma200Params.model_validate(params)
        closes = np.array([b.close for b in bars], dtype=np.float64)
        sma_trend = compute_sma_array(closes, p.ma_trend_period)
        sma_exit = compute_sma_array(closes, p.ma_exit_period)
        rsi_arr = compute_wilder_rsi_array(closes, p.rsi_period)

        def eval_rsi2(i: int):
            if i < p.ma_trend_period + 1:
                return None
            ma200 = float(sma_trend[i])
            ma5 = float(sma_exit[i])
            rsi_val = float(rsi_arr[i])
            if np.isnan(ma200) or np.isnan(ma5) or np.isnan(rsi_val):
                return None

            close_now = float(closes[i])
            atr_now = atr[i]
            if atr_now <= 0:
                return None

            if close_now > ma200 and rsi_val <= p.rsi_buy_threshold:
                risk_dist = max(atr_now * p.sl_atr_mult, abs(close_now - ma200) * 0.5)
                sl = close_now - risk_dist
                zkey = f"{sym}|{strategy.id}|BUY|{int(bars[i].timestamp.timestamp())}"
                return (
                    Direction.BUY,
                    sl,
                    zkey,
                    f"{p.ma_trend_period}MA üstü dip alımı · RSI({p.rsi_period})={rsi_val:.1f}",
                )

            if p.allow_short and close_now < ma200 and rsi_val >= p.rsi_sell_threshold:
                risk_dist = max(atr_now * p.sl_atr_mult, abs(ma200 - close_now) * 0.5)
                sl = close_now + risk_dist
                zkey = f"{sym}|{strategy.id}|SELL|{int(bars[i].timestamp.timestamp())}"
                return (
                    Direction.SELL,
                    sl,
                    zkey,
                    f"{p.ma_trend_period}MA altı tepe satışı · RSI({p.rsi_period})={rsi_val:.1f}",
                )
            return None

        def exit_rsi2(i: int, open_pos: dict[str, Any]) -> tuple[str, float] | None:
            # Orijinal Connors çıkışı: kapanış SMA(5) üzerine (BUY) veya altına (SELL) geçince kâr al
            if p.use_sma5_exit:
                ma5 = float(sma_exit[i])
                if not np.isnan(ma5):
                    if open_pos["direction"] == Direction.BUY and bars[i].close >= ma5:
                        return (f"SMA{p.ma_exit_period}_EXIT", bars[i].close)
                    if open_pos["direction"] == Direction.SELL and bars[i].close <= ma5:
                        return (f"SMA{p.ma_exit_period}_EXIT", bars[i].close)
            # Zaman stopu (0 = kapalı)
            if p.max_hold_bars > 0 and (i - open_pos["entry_idx"]) >= p.max_hold_bars:
                return ("TIME_EXIT", bars[i].close)
            return None

        return eval_rsi2, exit_rsi2

    if strategy.id == "smc_full_suite":
        p = SmcFullSuiteParams.model_validate(params)
        bundle = cache.bundle(p.swing_length, join_consecutive_fvg=p.join_consecutive_fvg)

        # 1. Onaylı BOS/CHoCH (broken_index <= i)
        all_bos = sorted(bundle.get("all_bos_choch") or [], key=lambda x: x["broken_index"])
        bos_brk_indices = [b["broken_index"] for b in all_bos]

        # 2. Onaylı FVG (confirmed_index <= i, mitigated_index is None or > i)
        all_fvgs = sorted(bundle.get("all_fvgs") or [], key=lambda x: x["confirmed_index"])
        fvg_conf_indices = [f["confirmed_index"] for f in all_fvgs]

        # 3. %100 sıfır look-ahead & survivorship-bias'sız kronolojik Swing + OB + Retracement aralığı
        swings = _detect_swings(bars, p.swing_length)
        swings_by_conf: dict[int, list[Any]] = {}
        for s in swings:
            swings_by_conf.setdefault(s.confirmed_idx, []).append(s)

        vols = [float(b.volume) for b in bars]
        if not any(v > 0 for v in vols):
            vols = [1.0 for _ in bars]

        last_sh = None
        last_sl = None
        sh_broken = False
        sl_broken = False
        active_obs_state: list[dict[str, Any]] = []
        obs_by_confirm: dict[int, list[dict[str, Any]]] = {}
        swing_hi_at: list[float | None] = [None] * n
        swing_lo_at: list[float | None] = [None] * n

        for idx_b in range(n):
            for s in swings_by_conf.get(idx_b, []):
                if s.kind == "H":
                    last_sh = s
                    sh_broken = False
                else:
                    last_sl = s
                    sl_broken = False

            swing_hi_at[idx_b] = last_sh.price if last_sh is not None else None
            swing_lo_at[idx_b] = last_sl.price if last_sl is not None else None

            b = bars[idx_b]
            still_open: list[dict[str, Any]] = []
            for ob in active_obs_state:
                if ob["direction"] == "bullish" and b.low < ob["bottom"]:
                    ob["mitigated_index"] = idx_b
                    continue
                if ob["direction"] == "bearish" and b.high > ob["top"]:
                    ob["mitigated_index"] = idx_b
                    continue
                still_open.append(ob)
            active_obs_state = still_open

            vol_cur = vols[idx_b]
            vol_prev1 = vols[idx_b - 1] if idx_b >= 1 else 0.0
            vol_prev2 = vols[idx_b - 2] if idx_b >= 2 else 0.0

            if last_sh is not None and not sh_broken and b.close > last_sh.price:
                sh_broken = True
                seg_start = last_sh.idx + 1
                ob_i = (
                    min(range(seg_start, idx_b), key=lambda k: bars[k].low)
                    if idx_b > seg_start
                    else max(0, idx_b - 1)
                )
                high_v = vol_cur + vol_prev1
                low_v = vol_prev2
                max_v = max(high_v, low_v)
                pct = (min(high_v, low_v) / max_v * 100.0) if max_v > 0 else 100.0
                ob_item = {
                    "index": ob_i,
                    "confirmed_index": idx_b,
                    "start_time": int(bars[ob_i].timestamp.timestamp()),
                    "direction": "bullish",
                    "top": float(bars[ob_i].high),
                    "bottom": float(bars[ob_i].low),
                    "strength": float(pct),
                    "mitigated_index": None,
                    "label": "OB+",
                }
                active_obs_state.append(ob_item)
                obs_by_confirm.setdefault(idx_b, []).append(ob_item)

            if last_sl is not None and not sl_broken and b.close < last_sl.price:
                sl_broken = True
                seg_start = last_sl.idx + 1
                ob_i = (
                    max(range(seg_start, idx_b), key=lambda k: bars[k].high)
                    if idx_b > seg_start
                    else max(0, idx_b - 1)
                )
                low_v = vol_cur + vol_prev1
                high_v = vol_prev2
                max_v = max(high_v, low_v)
                pct = (min(high_v, low_v) / max_v * 100.0) if max_v > 0 else 100.0
                ob_item = {
                    "index": ob_i,
                    "confirmed_index": idx_b,
                    "start_time": int(bars[ob_i].timestamp.timestamp()),
                    "direction": "bearish",
                    "top": float(bars[ob_i].high),
                    "bottom": float(bars[ob_i].low),
                    "strength": float(pct),
                    "mitigated_index": None,
                    "label": "OB-",
                }
                active_obs_state.append(ob_item)
                obs_by_confirm.setdefault(idx_b, []).append(ob_item)

        all_obs_sorted = sorted(
            (item for grp in obs_by_confirm.values() for item in grp),
            key=lambda x: x["confirmed_index"],
        )
        ob_conf_indices = [o["confirmed_index"] for o in all_obs_sorted]

        # 4. Nedensel Likidite Sweep indeksleri
        max_poi_age = p.bos_lookback_bars + 25
        sweeps = _detect_sweeps(bars, swings, max_poi_age)
        sweep_indices = [sw.idx for sw in sweeps]

        # 5. Üst Zaman Dilimi Previous High/Low (smc.previous_high_low — vektörize & nedensel)
        phl_df = compute_smc_previous_hl(bundle["df"], time_frame=p.htf_timeframe)
        ph_arr = phl_df["PreviousHigh"].to_numpy() if (phl_df is not None and len(phl_df) == n) else None
        pl_arr = phl_df["PreviousLow"].to_numpy() if (phl_df is not None and len(phl_df) == n) else None
        brk_hi_arr = phl_df["BrokenHigh"].to_numpy() if (phl_df is not None and len(phl_df) == n) else None
        brk_lo_arr = phl_df["BrokenLow"].to_numpy() if (phl_df is not None and len(phl_df) == n) else None

        min_warmup = max(45, p.swing_length * 2 + 12)

        def eval_smc_full_suite(i: int):
            if i < min_warmup:
                return None

            # Seans filtresi (smc.sessions UTC penceresi)
            bar_ts = bars[i].timestamp
            in_req_sess = is_in_smc_session_utc(bar_ts, p.session_filter)
            if not in_req_sess:
                return None

            # 1. Onaylı BOS/CHoCH
            pos = bisect.bisect_right(bos_brk_indices, i) - 1
            if pos < 0:
                return None
            latest_bos = all_bos[pos]
            if (i - latest_bos["broken_index"]) > p.bos_lookback_bars:
                return None

            bias_str = str(latest_bos["direction"])
            bias_dir = Direction.BUY if bias_str == "bullish" else Direction.SELL
            atr_now = atr[i]
            live = bars[i].close

            # 2. Retracement / Discount-Premium / OTE kontrolü
            sw_hi = swing_hi_at[i]
            sw_lo = swing_lo_at[i]
            retrace_pct: float | None = None
            if sw_hi is not None and sw_lo is not None and sw_hi > sw_lo:
                span = sw_hi - sw_lo
                retrace_pct = (
                    ((sw_hi - live) / span) * 100.0
                    if bias_dir == Direction.BUY
                    else ((live - sw_lo) / span) * 100.0
                )
            if retrace_pct is None:
                if p.min_retracement_pct > 0:
                    return None
                in_ote = False
            else:
                if not (p.min_retracement_pct <= retrace_pct <= p.max_retracement_pct):
                    return None
                in_ote = 61.8 <= retrace_pct <= 79.0

            # 3. Aktif OB ve FVG listelerini i anındaki nedensel görünümle topla
            cand_obs: list[dict[str, Any]] = []
            o_pos = bisect.bisect_left(ob_conf_indices, i) - 1
            while o_pos >= 0:
                ob = all_obs_sorted[o_pos]
                if (i - ob["confirmed_index"]) > max_poi_age:
                    break
                mit_idx = ob["mitigated_index"]
                if (
                    ob["direction"] == bias_str
                    and ob["strength"] >= p.min_ob_strength_pct
                    and (mit_idx is None or mit_idx > i)
                ):
                    cand_obs.append(ob)
                o_pos -= 1

            cand_fvgs: list[dict[str, Any]] = []
            f_pos = bisect.bisect_right(fvg_conf_indices, i) - 1
            while f_pos >= 0:
                f = all_fvgs[f_pos]
                if (i - f["index"]) > max_poi_age:
                    break
                mit_idx = f["mitigated_index"]
                if (
                    f["direction"] == bias_str
                    and (mit_idx is None or mit_idx > i)
                    and (atr_now <= 0 or (f["top"] - f["bottom"]) >= 0.15 * atr_now)
                ):
                    cand_fvgs.append(f)
                f_pos -= 1

            pad = p.zone_pad_atr * atr_now
            poi, in_zone, has_ob_fvg = _select_poi(cand_obs, cand_fvgs, live, pad, atr_now, p.poi_mode)
            if poi is None or not in_zone:
                return None

            # 4. Likidite sweep kontrolü
            s_pos = bisect.bisect_right(sweep_indices, i) - 1
            has_swept = s_pos >= 0 and (i - sweep_indices[s_pos]) <= max_poi_age
            if p.require_liquidity_sweep and not has_swept:
                return None

            # 5. HTF Previous High/Low puanlaması
            htf_pts = 0
            if ph_arr is not None and pl_arr is not None and brk_hi_arr is not None and brk_lo_arr is not None:
                ph_v = float(ph_arr[i])
                pl_v = float(pl_arr[i])
                if not np.isnan(ph_v) and not np.isnan(pl_v):
                    if bias_dir == Direction.BUY and (live < ph_v - 0.1 * atr_now or int(brk_hi_arr[i]) == 1):
                        htf_pts = 5
                    elif bias_dir == Direction.SELL and (live > pl_v + 0.1 * atr_now or int(brk_lo_arr[i]) == 1):
                        htf_pts = 5

            # 6. Toplam Confluence Puanı
            in_kz = is_in_smc_session_utc(bar_ts, "Killzones")
            score = (
                25  # structure
                + 20  # poi_zone
                + 10  # poi_touch
                + (10 if has_ob_fvg else 0)
                + 10  # retracement_dp
                + (5 if in_ote else 0)
                + (10 if has_swept else 0)
                + htf_pts
                + (5 if (in_kz or p.session_filter != "All") else 0)
            )
            if score < p.min_confluence_score:
                return None

            # 7. Yapısal SL + Risk/ATR bandı
            z_top = float(poi["top"])
            z_bot = float(poi["bottom"])
            buf = p.sl_buffer_atr * atr_now
            sl = (z_bot - buf) if bias_dir == Direction.BUY else (z_top + buf)
            risk_dist = abs(live - sl)
            r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
            if not (risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr):
                return None

            zkey = f"{sym}|{strategy.id}|{bias_dir.value}|{poi['start_time']}|{round(z_top,5)}|{round(z_bot,5)}"
            reason = f"SMC Full Suite ({bias_dir.value}): {latest_bos['label']} + {poi['label']}"
            if in_ote:
                reason += " + OTE"
            if has_swept:
                reason += " + Sweep"
            return (bias_dir, sl, zkey, reason)

        return eval_smc_full_suite, None

    # Özel (kullanıcı tanımlı) stratejiler için genel kayan pencereli sıfır-lookahead yol
    window_size = 240

    def eval_generic(i: int):
        if i < 50:
            return None
        start_idx = max(0, i + 1 - window_size)
        ctx = StrategyContext(
            symbol=sym,
            timeframe=eff_tf,
            bars=bars[start_idx : i + 1],
            live_price=bars[i].close,
            tp_r_multiple=req.tp_r_multiple,
            params=params,
        )
        dec = strategy.evaluate(ctx)
        if dec.setup in (Direction.BUY, Direction.SELL) and dec.stop_loss is not None:
            return (dec.setup, dec.stop_loss, dec.zone_key, dec.reason)
        return None

    return eval_generic, None


def _warmup_timedelta(tf: str) -> timedelta:
    """Her zaman dilimi için 200MA/SMC ısınmasını sağlayacak takvim ön-tamponu (~230+ işlem mumu)."""
    return {
        "1m": timedelta(days=3),
        "5m": timedelta(days=5),
        "15m": timedelta(days=8),
        "30m": timedelta(days=12),
        "1h": timedelta(days=20),
        "4h": timedelta(days=65),
        "1d": timedelta(days=365),
        "1w": timedelta(days=1800),
    }.get(tf.lower(), timedelta(days=20))


def _empty_strategy_result(
    strategy: BaseStrategy,
    params: dict[str, Any],
    initial_balance: float,
    timeframe: str,
    warning: str,
    bars_count: int = 0,
) -> dict[str, Any]:
    metrics = _compute_metrics([], initial_balance, initial_balance, 0.0, 0.0)
    return {
        "strategy_id": strategy.id,
        "strategy_name": strategy.name,
        "timeframe": timeframe,
        "bars_count": bars_count,
        "warmup_bars": 0,
        "coverage_years": 0.0,
        "start_time": None,
        "end_time": None,
        "warning": warning,
        "params": params,
        "metrics": metrics,
        "shield_stats": {
            "blocked_by_news": 0,
            "blocked_by_calendar": 0,
            "blocked_by_session": 0,
            "avg_spread_pips": 0.0,
        },
        "yearly_breakdown": [],
        "equity_curve": [],
        "trades": [],
    }


def _simulate_single_strategy(
    bars: list[OHLCVBar],
    strategy: BaseStrategy,
    req: BacktestRequest,
    params: dict[str, Any],
    cache: _CausalPrecomputeCache,
    news_guard: EconomicCalendarService | None = None,
    timeframe: str | None = None,
    eval_start_ts: float | None = None,
) -> dict[str, Any]:
    spec = infer_instrument_spec(req.symbol)
    n = len(bars)
    eff_tf = (timeframe or req.timeframe).lower()
    is_daily_tf = eff_tf in ("1d", "1w")
    warmup = min(80, max(45, n // 20))

    signal_fn, dynamic_exit_fn = _make_causal_signal_fn(
        strategy, bars, req, params, cache, timeframe=eff_tf
    )

    equity = float(req.initial_balance)
    peak_equity = equity
    max_dd_usd = 0.0
    max_dd_pct = 0.0

    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    used_zones: set[str] = set()
    cooldown_until_idx = -1
    open_pos: dict[str, Any] | None = None
    blocked_by_news = 0
    blocked_by_calendar = 0
    blocked_by_session = 0
    spread_samples: list[float] = []

    def _half_spread_price(ts: datetime) -> float:
        if req.use_dynamic_spread:
            # 1D mum damgaları NY Close (21:00/22:00 UTC) veya 00:00 UTC rollover/Asya saatine düşer;
            # günlük işlemlerde yapay rollover spread cezası yerine normal likit Londra/NY seans spread'i kullanılır.
            spread_ts = ts.replace(hour=13, minute=0, second=0, microsecond=0) if is_daily_tf else ts
            sp_pips = estimate_spread_pips(req.symbol, spread_ts)
            spread_samples.append(sp_pips)
            return (sp_pips * 0.5) * spec.pip_size
        return req.slippage_pips * spec.pip_size

    first_eval_idx = 0
    if eval_start_ts is not None:
        first_eval_idx = next(
            (idx for idx, b in enumerate(bars) if b.timestamp.timestamp() >= eval_start_ts),
            n,
        )
    eq_start_idx = max(warmup, first_eval_idx)
    if n > eq_start_idx:
        equity_curve.append(
            {
                "time": int(bars[eq_start_idx].timestamp.timestamp()),
                "equity": round(equity, 2),
                "drawdown_pct": 0.0,
            }
        )

    for i in range(warmup, n):
        bar = bars[i]

        # 1. Açık pozisyonun bar içi SL/TP kontrolü (önce SL — muhafazakâr kural)
        if open_pos is not None:
            direction: Direction = open_pos["direction"]
            sl = open_pos["stop_loss"]
            tp = open_pos["take_profit"]
            exit_reason: str | None = None
            exit_price: float | None = None

            exit_slip = _half_spread_price(bar.timestamp)
            if direction == Direction.BUY:
                if bar.open <= sl:
                    exit_reason, exit_price = "SL_HIT", bar.open - exit_slip
                elif bar.low <= sl:
                    exit_reason, exit_price = "SL_HIT", sl - exit_slip
                elif bar.open >= tp:
                    exit_reason, exit_price = "TP1_HIT", bar.open
                elif bar.high >= tp:
                    exit_reason, exit_price = "TP1_HIT", tp
            else:
                if bar.open >= sl:
                    exit_reason, exit_price = "SL_HIT", bar.open + exit_slip
                elif bar.high >= sl:
                    exit_reason, exit_price = "SL_HIT", sl + exit_slip
                elif bar.open <= tp:
                    exit_reason, exit_price = "TP1_HIT", bar.open
                elif bar.low <= tp:
                    exit_reason, exit_price = "TP1_HIT", tp

            if exit_reason is None and dynamic_exit_fn is not None and i > open_pos["entry_idx"]:
                dyn_hit = dynamic_exit_fn(i, open_pos)
                if dyn_hit is not None:
                    exit_reason, dyn_px = dyn_hit
                    exit_price = (
                        dyn_px - exit_slip if direction == Direction.BUY else dyn_px + exit_slip
                    )

            if exit_reason is not None and exit_price is not None:
                gross_pnl, _, sl_risk, _, _, _ = calculate_trade_metrics(
                    req.symbol,
                    direction,
                    open_pos["entry_price"],
                    exit_price,
                    sl,
                    tp,
                    open_pos["lot_size"],
                )
                notional = open_pos["entry_price"] * open_pos["lot_size"] * spec.contract_size
                if spec.quote_is_jpy and open_pos["entry_price"] > 0:
                    notional /= open_pos["entry_price"]
                fee = round(notional * (req.commission_bps / 10000.0) * 2.0, 2)
                net_pnl = round(gross_pnl - fee, 2)
                equity = round(equity + net_pnl, 2)
                if equity > peak_equity:
                    peak_equity = equity
                dd_usd = round(peak_equity - equity, 2)
                dd_pct = round((dd_usd / peak_equity) * 100.0, 2) if peak_equity > 0 else 0.0
                if dd_usd > max_dd_usd:
                    max_dd_usd = dd_usd
                if dd_pct > max_dd_pct:
                    max_dd_pct = dd_pct

                r_mult = round(net_pnl / sl_risk, 2) if sl_risk > 0 else 0.0
                trades.append(
                    {
                        "id": len(trades) + 1,
                        "strategy_id": strategy.id,
                        "strategy_name": strategy.name,
                        "symbol": normalize_symbol(req.symbol),
                        "direction": direction.value,
                        "entry_time": open_pos["entry_time"],
                        "exit_time": int(bar.timestamp.timestamp()),
                        "year": bar.timestamp.year,
                        "entry_price": round(open_pos["entry_price"], spec.digits),
                        "exit_price": round(exit_price, spec.digits),
                        "stop_loss": round(sl, spec.digits),
                        "take_profit": round(tp, spec.digits),
                        "lot_size": open_pos["lot_size"],
                        "gross_pnl": gross_pnl,
                        "fee": fee,
                        "pnl": net_pnl,
                        "r_multiple": r_mult,
                        "exit_reason": exit_reason,
                        "reason": open_pos["reason"],
                    }
                )
                equity_curve.append(
                    {
                        "time": int(bar.timestamp.timestamp()),
                        "equity": equity,
                        "drawdown_pct": dd_pct,
                    }
                )
                open_pos = None
                cooldown_until_idx = i + req.reentry_cooldown_bars

        # 2. Yeni giriş değerlendirmesi (sıfır look-ahead, sonraki mum açılışından dolum)
        # SweepChoch gibi durum tutan stratejiler için ısınma mumlarında da signal_fn çağrılır
        sig = signal_fn(i)
        if eval_start_ts is not None and bar.timestamp.timestamp() < eval_start_ts:
            continue
        if open_pos is not None or i >= n - 1 or i < cooldown_until_idx or sig is None:
            continue

        # Günlük (1D/1W) mum damgası gün kapanışıdır (NY Close yazın 21:00 UTC -> rollover/CME saati);
        # gün-içi rollover/CME/Killzone blokları günlük mumlarda yanlış pozitif üreteceğinden yalnızca intraday TF'de uygulanır.
        if not is_daily_tf:
            if req.use_calendar_shield and calendar_block(req.symbol, bar.timestamp) is not None:
                blocked_by_calendar += 1
                continue

            if req.use_news_shield and news_guard is not None:
                if news_guard.blocks_symbol(req.symbol, bar.timestamp) is not None:
                    blocked_by_news += 1
                    continue

            if req.killzone_only and not detect_session(bar.timestamp)["killzone"]:
                blocked_by_session += 1
                continue

        sig_dir, sl, zone_key, reason = sig
        if zone_key and zone_key in used_zones:
            continue

        next_bar = bars[i + 1]
        entry_slip = _half_spread_price(next_bar.timestamp)
        entry_px = next_bar.open + entry_slip if sig_dir == Direction.BUY else next_bar.open - entry_slip
        if sig_dir == Direction.BUY and sl >= entry_px:
            continue
        if sig_dir == Direction.SELL and sl <= entry_px:
            continue

        risk_dist = abs(entry_px - sl)
        sign = 1.0 if sig_dir == Direction.BUY else -1.0
        tp = entry_px + sign * risk_dist * req.tp_r_multiple
        lot = risk_based_lot(
            symbol=req.symbol,
            direction=sig_dir,
            entry=entry_px,
            sl=sl,
            equity=equity,
            risk_pct=req.risk_pct,
        )

        open_pos = {
            "direction": sig_dir,
            "entry_idx": i + 1,
            "entry_time": int(next_bar.timestamp.timestamp()),
            "entry_price": entry_px,
            "stop_loss": sl,
            "take_profit": tp,
            "lot_size": lot,
            "reason": reason,
        }
        if zone_key:
            used_zones.add(zone_key)

    # Açık kalan pozisyonu son mum kapanışından kapat (EOD_CLOSE)
    if open_pos is not None and bars:
        last_bar = bars[-1]
        gross_pnl, _, sl_risk, _, _, _ = calculate_trade_metrics(
            req.symbol,
            open_pos["direction"],
            open_pos["entry_price"],
            last_bar.close,
            open_pos["stop_loss"],
            open_pos["take_profit"],
            open_pos["lot_size"],
        )
        notional = open_pos["entry_price"] * open_pos["lot_size"] * spec.contract_size
        if spec.quote_is_jpy and open_pos["entry_price"] > 0:
            notional /= open_pos["entry_price"]
        fee = round(notional * (req.commission_bps / 10000.0) * 2.0, 2)
        net_pnl = round(gross_pnl - fee, 2)
        equity = round(equity + net_pnl, 2)
        r_mult = round(net_pnl / sl_risk, 2) if sl_risk > 0 else 0.0
        trades.append(
            {
                "id": len(trades) + 1,
                "strategy_id": strategy.id,
                "strategy_name": strategy.name,
                "symbol": normalize_symbol(req.symbol),
                "direction": open_pos["direction"].value,
                "entry_time": open_pos["entry_time"],
                "exit_time": int(last_bar.timestamp.timestamp()),
                "year": last_bar.timestamp.year,
                "entry_price": round(open_pos["entry_price"], spec.digits),
                "exit_price": round(last_bar.close, spec.digits),
                "stop_loss": round(open_pos["stop_loss"], spec.digits),
                "take_profit": round(open_pos["take_profit"], spec.digits),
                "lot_size": open_pos["lot_size"],
                "gross_pnl": gross_pnl,
                "fee": fee,
                "pnl": net_pnl,
                "r_multiple": r_mult,
                "exit_reason": "EOD_CLOSE",
                "reason": open_pos["reason"],
            }
        )
        equity_curve.append(
            {
                "time": int(last_bar.timestamp.timestamp()),
                "equity": equity,
                "drawdown_pct": round(max(0.0, (peak_equity - equity) / peak_equity * 100.0), 2) if peak_equity > 0 else 0.0,
            }
        )

    metrics = _compute_metrics(trades, req.initial_balance, equity, max_dd_usd, max_dd_pct)
    yearly = _compute_yearly_breakdown(trades, req.initial_balance)
    avg_spread = round(sum(spread_samples) / len(spread_samples), 2) if spread_samples else req.slippage_pips
    eval_bars = bars[first_eval_idx:] if eval_start_ts is not None else bars
    eval_start_dt = eval_bars[0].timestamp if eval_bars else (bars[0].timestamp if bars else None)
    eval_end_dt = eval_bars[-1].timestamp if eval_bars else (bars[-1].timestamp if bars else None)
    cov_years = (
        round(max(0, (eval_end_dt - eval_start_dt).days) / 365.25, 2)
        if (eval_start_dt and eval_end_dt)
        else 0.0
    )
    return {
        "strategy_id": strategy.id,
        "strategy_name": strategy.name,
        "timeframe": eff_tf,
        "bars_count": len(eval_bars),
        "warmup_bars": first_eval_idx,
        "coverage_years": cov_years,
        "start_time": eval_start_dt.isoformat() if eval_start_dt else None,
        "end_time": eval_end_dt.isoformat() if eval_end_dt else None,
        "warning": None,
        "params": params,
        "metrics": metrics,
        "shield_stats": {
            "blocked_by_news": blocked_by_news,
            "blocked_by_calendar": blocked_by_calendar,
            "blocked_by_session": blocked_by_session,
            "avg_spread_pips": avg_spread,
        },
        "yearly_breakdown": yearly,
        "equity_curve": equity_curve,
        "trades": trades,
    }


def _compute_yearly_breakdown(trades: list[dict[str, Any]], initial_balance: float) -> list[dict[str, Any]]:
    by_year: dict[int, list[dict[str, Any]]] = {}
    for t in trades:
        y = int(t.get("year") or datetime.fromtimestamp(t["exit_time"], tz=timezone.utc).year)
        by_year.setdefault(y, []).append(t)

    rows: list[dict[str, Any]] = []
    running_eq = initial_balance
    for y in sorted(by_year):
        grp = by_year[y]
        start_eq = running_eq
        net = round(sum(t["pnl"] for t in grp), 2)
        wins = sum(1 for t in grp if t["pnl"] > 0)
        gp = sum(t["pnl"] for t in grp if t["pnl"] > 0)
        gl = abs(sum(t["pnl"] for t in grp if t["pnl"] < 0))
        pf = round(gp / gl, 2) if gl > 0 else (99.0 if gp > 0 else 0.0)
        avg_r = round(sum(t["r_multiple"] for t in grp) / len(grp), 2) if grp else 0.0
        ret_pct = round((net / start_eq) * 100.0, 2) if start_eq > 0 else 0.0
        running_eq = round(running_eq + net, 2)
        rows.append(
            {
                "year": y,
                "trades": len(grp),
                "wins": wins,
                "win_rate_pct": round((wins / len(grp)) * 100.0, 1) if grp else 0.0,
                "net_pnl": net,
                "return_pct": ret_pct,
                "profit_factor": pf,
                "avg_r": avg_r,
            }
        )
    return rows


def _compute_metrics(
    trades: list[dict[str, Any]],
    initial_balance: float,
    final_balance: float,
    max_dd_usd: float,
    max_dd_pct: float,
) -> dict[str, Any]:
    total = len(trades)
    net_pnl = round(final_balance - initial_balance, 2)
    net_ret = round((net_pnl / initial_balance) * 100.0, 2) if initial_balance > 0 else 0.0

    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    gross_pnl_total = round(sum(t.get("gross_pnl", t["pnl"]) for t in trades), 2)
    total_fees = round(sum(t.get("fee", 0.0) for t in trades), 2)

    avg_win_usd = round(gross_profit / len(wins), 2) if wins else 0.0
    avg_loss_usd = round(-gross_loss / len(losses), 2) if losses else 0.0
    avg_win_r = round(sum(t["r_multiple"] for t in wins) / len(wins), 2) if wins else 0.0
    avg_loss_r = round(sum(t["r_multiple"] for t in losses) / len(losses), 2) if losses else 0.0
    payoff_ratio = round(avg_win_usd / abs(avg_loss_usd), 2) if avg_loss_usd != 0 else 0.0

    win_rate = round((len(wins) / total) * 100.0, 2) if total > 0 else 0.0
    if gross_loss > 0:
        profit_factor = round(gross_profit / gross_loss, 2)
    elif gross_profit > 0:
        profit_factor = 99.0
    else:
        profit_factor = 0.0

    r_vals = [t["r_multiple"] for t in trades]
    avg_r = round(sum(r_vals) / total, 3) if total > 0 else 0.0
    expectancy = round(net_pnl / total, 2) if total > 0 else 0.0

    sharpe = 0.0
    if total >= 2:
        mean_r = sum(r_vals) / total
        var = sum((x - mean_r) ** 2 for x in r_vals) / (total - 1)
        std = math.sqrt(var)
        if std > 0:
            sharpe = round((mean_r / std) * math.sqrt(total), 2)

    return {
        "initial_balance": round(initial_balance, 2),
        "final_balance": round(final_balance, 2),
        "gross_pnl": gross_pnl_total,
        "total_fees": total_fees,
        "net_pnl": net_pnl,
        "net_return_pct": net_ret,
        "total_trades": total,
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate_pct": win_rate,
        "avg_win_usd": avg_win_usd,
        "avg_loss_usd": avg_loss_usd,
        "avg_win_r": avg_win_r,
        "avg_loss_r": avg_loss_r,
        "payoff_ratio": payoff_ratio,
        "profit_factor": profit_factor,
        "max_drawdown_usd": round(max_dd_usd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "avg_r": avg_r,
        "expectancy_usd": expectancy,
        "sharpe_ratio": sharpe,
    }


def _parse_date_opt(val: str | None) -> datetime | None:
    if not val:
        return None
    dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class BacktestEngine:
    def __init__(
        self,
        router: MarketDataRouter,
        registry: StrategyRegistry,
        db: DatabaseManager,
        news_guard: EconomicCalendarService | None = None,
        settings: StrategySettingsService | None = None,
    ) -> None:
        self.router = router
        self.registry = registry
        self.db = db
        self.news_guard = news_guard or EconomicCalendarService()
        self.settings = settings or StrategySettingsService(db=db, registry=registry, news_guard=self.news_guard)

    async def _load_dataset_for_tf(
        self,
        req: BacktestRequest,
        tf: str,
        eval_start_dt: datetime | None,
        eval_end_dt: datetime | None,
    ) -> tuple[list[OHLCVBar], str, dict[str, Any] | None, float | None]:
        archive_meta: dict[str, Any] | None = None
        eval_start_ts: float | None = None

        if req.source == "archive":
            # Isınma tamponu (örn. 1D 200MA için dönem başından önce ekstra 365 takvim günü)
            pad = _warmup_timedelta(tf)
            if eval_start_dt is not None:
                load_start = eval_start_dt - pad
                eval_start_ts = eval_start_dt.timestamp()
            else:
                load_start = None

            bars, archive_meta = await self.router.archive.load_bars(
                symbol=req.symbol,
                timeframe=tf,
                years=int(math.ceil(req.years)) if req.years >= 1 else 1,
                start_date=load_start,
                end_date=eval_end_dt,
                auto_sync=True,
                stitch_live=True,
                session_align=req.candle_align,
            )
            if bars and eval_start_ts is not None and bars[-1].timestamp.timestamp() <= eval_start_ts:
                eval_start_ts = bars[-1].timestamp.timestamp() - req.years * 365.25 * 86400
            if bars and eval_start_ts is None and not req.start_date:
                # Yıllık aralık son mumdan geriye doğru sabitlenir; önceki mumlar ısınma tamponu olur
                cutoff = bars[-1].timestamp.timestamp() - req.years * 365.25 * 86400
                if bars[0].timestamp.timestamp() < cutoff:
                    eval_start_ts = cutoff
            used_source = str(archive_meta["source"])
        else:
            bars, used_source = await self.router.get_bars(
                symbol=req.symbol,
                timeframe=tf,
                limit=req.limit,
                closed_only=True,
                source=req.source,
                csv_name=req.csv_name,
                cache_ttl_seconds=0.0,
            )

        bars = closed_only_bars(bars)
        return bars, used_source, archive_meta, eval_start_ts

    async def run(self, req: BacktestRequest) -> dict[str, Any]:
        valid_sids = [sid for sid in req.strategy_ids if self.registry.get(sid) is not None]
        if not valid_sids:
            raise ValueError("Geçerli strateji seçilmedi")

        effective_mode = (
            "strategy_default"
            if (req.timeframe_mode == "strategy_default" or req.timeframe.lower() == "auto")
            else "fixed"
        )
        timeframe_note: str | None = None

        # Her stratejinin hedef zaman dilimini belirle
        strat_tf_map: dict[str, str] = {}
        if effective_mode == "strategy_default":
            if req.source == "csv":
                fallback_tf = "15m" if req.timeframe.lower() == "auto" else req.timeframe.lower()
                for sid in valid_sids:
                    strat_tf_map[sid] = fallback_tf
                timeframe_note = (
                    f"Yerel CSV dosyası tek zaman dilimi içerdiği için tüm stratejiler {fallback_tf.upper()} ile koşuldu."
                )
            else:
                for sid in valid_sids:
                    strat_tf_map[sid] = self.settings.get_effective_timeframe(sid).lower()
                if req.source != "archive" and len(set(strat_tf_map.values())) > 1:
                    timeframe_note = (
                        "Canlı geçmiş (limit bazlı) farklı zaman dilimlerinde farklı tarih aralığı kapsar; "
                        "eşit tarih aralığında karşılaştırma için 'Tarihsel Arşiv (4 Yıl)' önerilir."
                    )
        else:
            fixed_tf = req.timeframe.lower()
            for sid in valid_sids:
                strat_tf_map[sid] = fixed_tf

        tf_groups: dict[str, list[str]] = {}
        for sid in valid_sids:
            tf_groups.setdefault(strat_tf_map[sid], []).append(sid)

        # Arşiv kaynağında tüm TF grupları için birebir aynı takvim penceresi
        req_start_dt = _parse_date_opt(req.start_date)
        req_end_dt = _parse_date_opt(req.end_date)
        if req.source == "archive" and req_start_dt is None:
            anchor_end = req_end_dt or datetime.now(timezone.utc)
            req_start_dt = anchor_end - timedelta(days=req.years * 365.25)

        # Her benzersiz TF verisini tek kez yükle
        datasets: dict[str, tuple[list[OHLCVBar], str, dict[str, Any] | None, float | None]] = {}
        for tf in tf_groups:
            datasets[tf] = await self._load_dataset_for_tf(req, tf, req_start_dt, req_end_dt)

        # En az bir TF grubunda >= 60 mum olmalı
        ready_tfs = [tf for tf, (b, _, _, _) in datasets.items() if len(b) >= 60]
        if not ready_tfs:
            max_len = max((len(b) for b, _, _, _ in datasets.values()), default=0)
            raise ValueError(
                f"Backtest için yeterli mum yok ({max_len} mum bulundu, en az 60 gerekli)"
            )

        # CPU-yoğun ön-hesaplama ve simülasyonu event loop'u bloklamadan thread'de koştur
        def _execute_all():
            results_by_sid: dict[str, dict[str, Any]] = {}
            timeframe_charts: dict[str, dict[str, Any]] = {}

            for tf, grp_sids in tf_groups.items():
                bars, _, _, eval_start_ts = datasets[tf]
                if len(bars) < 60:
                    warn = f"{tf.upper()} zaman diliminde yeterli mum yok ({len(bars)}/60)"
                    for sid in grp_sids:
                        strat = self.registry.get(sid)
                        if strat is None:
                            continue
                        params = self.settings.get_effective_params(sid, req.strategy_params.get(sid))
                        results_by_sid[sid] = _empty_strategy_result(
                            strat, params, req.initial_balance, tf, warn, bars_count=len(bars)
                        )
                    continue

                cache = _CausalPrecomputeCache(bars)
                for sid in grp_sids:
                    strat = self.registry.get(sid)
                    if strat is None:
                        continue
                    params = self.settings.get_effective_params(sid, req.strategy_params.get(sid))
                    results_by_sid[sid] = _simulate_single_strategy(
                        bars,
                        strat,
                        req,
                        params,
                        cache,
                        news_guard=self.news_guard,
                        timeframe=tf,
                        eval_start_ts=eval_start_ts,
                    )

                tail_bars = bars[-min(len(bars), 500) :]
                tail_bundle = compute_smc_overlays(tail_bars, swing_length=5)
                overlays = dict(tail_bundle["overlays"])
                indicator_lines: list[dict[str, Any]] = []
                if "rsi2_ma200_dip" in grp_sids:
                    rsi_eff = self.settings.get_effective_params(
                        "rsi2_ma200_dip", req.strategy_params.get("rsi2_ma200_dip")
                    )
                    rsi_p = Rsi2Ma200Params.model_validate(rsi_eff)
                    ma_src = bars[-min(len(bars), 1200 + rsi_p.ma_trend_period) :]
                    all_lines = build_ma_overlay_lines(ma_src, rsi_p.ma_trend_period, rsi_p.ma_exit_period)
                    min_chart_t = int(bars[-min(len(bars), 1200)].timestamp.timestamp())
                    indicator_lines.extend(
                        {**ln, "points": [pt for pt in ln["points"] if pt["time"] >= min_chart_t]}
                        for ln in all_lines
                    )
                if "smc_full_suite" in grp_sids:
                    smc_eff = self.settings.get_effective_params(
                        "smc_full_suite", req.strategy_params.get("smc_full_suite")
                    )
                    smc_p = SmcFullSuiteParams.model_validate(smc_eff)
                    indicator_lines.extend(
                        build_smc_confluence_overlay_lines(
                            tail_bars,
                            htf_timeframe=smc_p.htf_timeframe,
                            swing_length=smc_p.swing_length,
                        )
                    )
                if indicator_lines:
                    overlays["indicator_lines"] = indicator_lines

                eval_bars = (
                    [b for b in bars if b.timestamp.timestamp() >= eval_start_ts]
                    if eval_start_ts is not None
                    else bars
                )
                first_b = eval_bars[0] if eval_bars else bars[0]
                last_b = eval_bars[-1] if eval_bars else bars[-1]
                cov = round(max(0, (last_b.timestamp - first_b.timestamp).days) / 365.25, 2)
                timeframe_charts[tf] = {
                    "timeframe": tf,
                    "bars_count": len(eval_bars),
                    "total_bars_with_warmup": len(bars),
                    "warmup_bars": len(bars) - len(eval_bars),
                    "coverage_years": cov,
                    "start_time": first_b.timestamp.isoformat(),
                    "end_time": last_b.timestamp.isoformat(),
                    "bars": [b.to_chart_dict() for b in bars[-min(len(bars), 1200) :]],
                    "overlays": overlays,
                }

            ordered_results = [results_by_sid[sid] for sid in valid_sids if sid in results_by_sid]
            return ordered_results, timeframe_charts

        strategy_results, timeframe_charts = await asyncio.to_thread(_execute_all)
        if not strategy_results:
            raise ValueError("Geçerli strateji seçilmedi")

        primary_tf = next(
            (r["timeframe"] for r in strategy_results if r["timeframe"] in timeframe_charts),
            ready_tfs[0],
        )
        primary_chart = timeframe_charts[primary_tf]
        primary_bars, used_source, archive_meta, _ = datasets[primary_tf]
        unique_tfs = list(tf_groups.keys())
        display_tf = primary_tf if len(unique_tfs) == 1 else "auto"

        run_id = f"BT-{uuid.uuid4().hex[:10].upper()}"
        summary_list = [
            {
                "strategy_id": r["strategy_id"],
                "strategy_name": r["strategy_name"],
                "timeframe": r["timeframe"],
                "bars_count": r["bars_count"],
                "warning": r.get("warning"),
                **r["metrics"],
            }
            for r in strategy_results
        ]

        nonzero_vol_pct = (
            round((sum(1 for b in primary_bars if b.volume > 0) / len(primary_bars)) * 100.0, 1)
            if primary_bars
            else 0.0
        )

        result = {
            "run_id": run_id,
            "symbol": normalize_symbol(req.symbol),
            "timeframe": display_tf,
            "primary_timeframe": primary_tf,
            "timeframe_mode": effective_mode,
            "timeframes_used": unique_tfs,
            "timeframe_note": timeframe_note,
            "source": used_source,
            "bars_count": primary_chart["bars_count"],
            "coverage_years": primary_chart["coverage_years"],
            "start_time": primary_chart["start_time"],
            "end_time": primary_chart["end_time"],
            "bars": primary_chart["bars"],
            "overlays": primary_chart["overlays"],
            "timeframe_charts": timeframe_charts,
            "comparison": summary_list,
            "results": strategy_results,
            "archive_meta": archive_meta,
            "data_health": {
                "volume_coverage_pct": nonzero_vol_pct,
                "volume_source": "m1_activity_volume" if "histdata" in used_source else "provider_volume",
                "price_basis": (
                    archive_meta.get("price_basis")
                    if archive_meta
                    else ("MID (ScoreCM)" if used_source == "biquote" else "LAST (Yahoo)" if used_source == "yahoo" else "CSV")
                ),
                "candle_align": archive_meta.get("candle_align", req.candle_align) if archive_meta else "utc",
                "stitch_gap_days": archive_meta.get("stitch_gap_days", 0.0) if archive_meta else 0.0,
                "gap_warning": archive_meta.get("gap_warning") if archive_meta else None,
                "spread_mode": "dynamic_session_spread" if req.use_dynamic_spread else "fixed_slippage",
                "news_calendar_status": self.news_guard.status(),
                "news_shield_active": bool(req.use_news_shield and self.news_guard.status()["ready"]),
                "killzone_only": req.killzone_only,
            },
        }

        self.db.save_backtest_run(
            run_id=run_id,
            symbol=req.symbol,
            timeframe=display_tf,
            source=used_source,
            strategies=[r["strategy_id"] for r in strategy_results],
            request_payload=req.model_dump(),
            summary_payload={
                "comparison": summary_list,
                "coverage_years": result["coverage_years"],
                "timeframes_used": unique_tfs,
            },
            result_payload=result,
        )
        return result
