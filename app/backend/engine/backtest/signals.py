"""Yerleşik stratejiler için O(N) sıfır look-ahead (causal) sinyal üreticileri."""

from __future__ import annotations

import bisect
from typing import Any

import numpy as np

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import BacktestRequest, Direction, OHLCVBar
from app.backend.engine.smc_causal import (
    calculate_atr,
    compute_smc_overlays,
    compute_smc_previous_hl,
    is_in_smc_session_utc,
)
from app.backend.strategies.base import BaseStrategy, StrategyContext
from app.backend.strategies.bos_fvg_retest import BosFvgParams
from app.backend.strategies.ob_liquidity import ObLiquidityParams
from app.backend.strategies.rsi2_ma200 import (
    Rsi2Ma200Params,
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
from app.backend.strategies.sweep_cisd_retest import (
    SweepCisdRetestParams,
    _bar_touched_ob,
    cisd_confirm_for_sweep,
    cisd_detect_sweeps,
    cisd_find_external_target,
    cisd_is_pre_retest_exhausted,
    cisd_rolling_sma,
    cisd_swings,
)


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
    htf_datasets: dict[str, list[OHLCVBar]] | None = None,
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

    custom_fn = strategy.make_backtest_signal_fn(
        bars,
        req,
        params,
        cache,
        timeframe=eff_tf,
        htf_datasets=htf_datasets,
    )
    if custom_fn is not None:
        return custom_fn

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

    if strategy.id == "sweep_cisd_retest":
        p = SweepCisdRetestParams.model_validate(params)
        sma_vals = cisd_rolling_sma(bars, p.trend_sma_period) if p.trend_sma_period > 0 else [None] * n
        min_req_idx = max(40, p.trend_sma_period) - 1
        sw_list = cisd_swings(bars, p.swing_k)
        sw_idx_arr = [s.idx for s in sw_list]
        sw_by_key = {(s.idx, s.kind): s for s in sw_list}
        sweeps = cisd_detect_sweeps(bars, sw_list, atr, p)

        setups_by_confirm: dict[int, list[dict[str, Any]]] = {}
        for swp in sweeps:
            st = cisd_confirm_for_sweep(bars, atr, swp, sw_by_key, n - 1, p)
            if st is None:
                continue
            if p.entry_mode == "retest" and cisd_is_pre_retest_exhausted(
                bars[st.cisd_idx], st, float(atr[st.cisd_idx]), p
            ):
                continue
            # BOS trailing için son 24 mumluk birikim bandının ana taban/tavan swing'ini bul
            internal_bos_lvl: float | None = None
            if p.trail_on_bos:
                want_opp = "L" if st.direction == "BEAR" else "H"
                lo_pos = bisect.bisect_left(sw_idx_arr, max(0, st.cisd_idx - 24))
                hi_pos = bisect.bisect_right(sw_idx_arr, st.cisd_idx)
                valid_int = []
                cisd_close = bars[st.cisd_idx].close
                for s in sw_list[lo_pos:hi_pos]:
                    if s.kind != want_opp or s.confirmed_idx > st.cisd_idx:
                        continue
                    if st.direction == "BEAR":
                        if s.price < cisd_close and not any(
                            bars[m].close < s.price for m in range(s.idx + 1, st.cisd_idx + 1)
                        ):
                            valid_int.append(s)
                    else:
                        if s.price > cisd_close and not any(
                            bars[m].close > s.price for m in range(s.idx + 1, st.cisd_idx + 1)
                        ):
                            valid_int.append(s)
                if valid_int:
                    internal_bos_lvl = (
                        min(s.price for s in valid_int)
                        if st.direction == "BEAR"
                        else max(s.price for s in valid_int)
                    )

            setups_by_confirm.setdefault(st.cisd_idx, []).append(
                {
                    "setup": st,
                    "touched": False,
                    "prev_touched": False,
                    "exhausted_prev": False,
                    "internal_bos_lvl": internal_bos_lvl,
                }
            )

        active_cisd_setups: list[dict[str, Any]] = []
        max_age_after_cisd = max(p.retest_window_bars, 1)

        def eval_sweep_cisd(i: int):
            if i in setups_by_confirm:
                active_cisd_setups.extend(setups_by_confirm[i])
                active_cisd_setups.sort(
                    key=lambda item: (item["setup"].cisd_idx, item["setup"].sweep_idx)
                )

            bar_i = bars[i]
            atr_now = float(atr[i]) if i < len(atr) else 0.0
            kept: list[dict[str, Any]] = []
            for item in active_cisd_setups:
                st = item["setup"]
                if (i - st.cisd_idx) > max_age_after_cisd:
                    continue
                if i > st.cisd_idx:
                    if st.direction == "BEAR" and bar_i.high > st.sweep_extreme:
                        continue
                    if st.direction == "BULL" and bar_i.low < st.sweep_extreme:
                        continue
                    if item["exhausted_prev"]:
                        continue
                    item["prev_touched"] = item["touched"]
                    if _bar_touched_ob(bar_i, st, p.zone_pad_atr * atr_now):
                        item["touched"] = True
                    elif (
                        p.entry_mode == "retest"
                        and not item["touched"]
                        and cisd_is_pre_retest_exhausted(bar_i, st, atr_now, p)
                    ):
                        item["exhausted_prev"] = True
                else:
                    item["prev_touched"] = False
                kept.append(item)
            active_cisd_setups[:] = kept

            if i < min_req_idx or not active_cisd_setups:
                return None

            chosen_item = active_cisd_setups[-1]
            st = chosen_item["setup"]
            direction = Direction.BUY if st.direction == "BULL" else Direction.SELL

            if p.trend_sma_period > 0:
                sma_i = sma_vals[i]
                if sma_i is not None:
                    if direction == Direction.BUY and bar_i.close < sma_i:
                        return None
                    if direction == Direction.SELL and bar_i.close > sma_i:
                        return None

            live = bar_i.close
            pad_now = p.zone_pad_atr * atr_now

            if p.entry_mode == "cisd_confirm":
                if i != st.cisd_idx:
                    return None
            else:
                if i == st.cisd_idx or chosen_item["prev_touched"]:
                    return None
                if st.direction == "BEAR":
                    in_zone_live = (st.cisd_level - pad_now) <= live <= st.sweep_extreme
                    wick_reject = (
                        bar_i.high >= (st.cisd_level - pad_now)
                        and bar_i.close <= st.sweep_extreme
                        and (st.cisd_level - live) <= (p.max_retest_drift_atr * atr_now)
                    )
                else:
                    in_zone_live = st.sweep_extreme <= live <= (st.cisd_level + pad_now)
                    wick_reject = (
                        bar_i.low <= (st.cisd_level + pad_now)
                        and bar_i.close >= st.sweep_extreme
                        and (live - st.cisd_level) <= (p.max_retest_drift_atr * atr_now)
                    )
                if not (in_zone_live or wick_reject):
                    return None

            sl = (
                st.sweep_extreme - p.sl_buffer_atr * atr_now
                if st.direction == "BULL"
                else st.sweep_extreme + p.sl_buffer_atr * atr_now
            )
            valid_sl_side = (sl < live) if direction == Direction.BUY else (sl > live)
            if not valid_sl_side:
                return None
            risk_dist = abs(live - sl)
            r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
            if risk_dist <= 0 or not (p.r_min_atr <= r_atr <= p.r_max_atr):
                return None

            lo_sw = bisect.bisect_left(sw_idx_arr, max(0, i - p.target_lookback_bars))
            hi_sw = bisect.bisect_right(sw_idx_arr, i)
            liq_target = cisd_find_external_target(
                bars,
                sw_list[lo_sw:hi_sw],
                st.direction,
                live,
                risk_dist,
                atr_now,
                i,
                p,
            )
            raw_tp = liq_target.tp_price if liq_target is not None else None
            reason_suffix = (
                f"Hedef {liq_target.kind} {liq_target.tp_price:.5g} ({liq_target.rr:.2f}R)"
                if liq_target is not None
                else f"TP {req.tp_r_multiple:g}R"
            )
            swp_ts = int(st.sweep_time.timestamp())
            zkey = (
                f"{sym}|{strategy.id}|{direction.value}|{swp_ts}|"
                f"{round(st.ob_top, 5)}|{round(st.ob_bottom, 5)}"
            )
            meta = {"internal_bos_lvl": chosen_item["internal_bos_lvl"]}
            return (
                direction,
                sl,
                zkey,
                f"Sweep + CISD Retest {direction.value} · {reason_suffix}",
                raw_tp,
                meta,
            )

        def exit_sweep_cisd(i: int, open_pos: dict[str, Any]) -> tuple[str, float] | None:
            if not p.trail_on_bos:
                return None
            # Not: Aktif trail_sl kontrolü muhafazakâr öncelik (SL -> TRAIL_SL -> TP) için
            # ana bar döngüsünde TP1_HIT'ten önce yürütülür; burada yalnızca yeni BOS kırılımı izlenir.
            if open_pos.get("trail_sl") is not None:
                return None
            bar_i = bars[i]
            meta = open_pos.get("meta") or {}
            bos_lvl = meta.get("internal_bos_lvl")
            if bos_lvl is not None:
                atr_i = float(atr[i]) if i < len(atr) else 0.0
                buf_t = 0.05 * atr_i
                if open_pos["direction"] == Direction.SELL and bar_i.close < bos_lvl:
                    cand = bar_i.high + buf_t
                    if cand < open_pos["stop_loss"]:
                        open_pos["trail_sl"] = cand
                elif open_pos["direction"] == Direction.BUY and bar_i.close > bos_lvl:
                    cand = bar_i.low - buf_t
                    if cand > open_pos["stop_loss"]:
                        open_pos["trail_sl"] = cand
            return None

        return eval_sweep_cisd, exit_sweep_cisd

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


