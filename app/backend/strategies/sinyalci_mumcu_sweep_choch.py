"""Sinyalci Mumcu — Sweep + CHoCH Reversal (Canlı Paket A / 07.12.2026 Birebir Port).

fvg.atolyehanem.com/#/strateji canlı karar zinciri ve oguzgokyar/Sinyalci_Mumcu
`src/smc/sweep_reversal.py` + `src/smc/sweep_anatomy.py` çekirdeğiyle %100 pariteli
(sıfır look-ahead, önek-eşdeğer) strateji modülü:

1. Kapanmış H1 mumları (en az 40 bar) + saf rolling SMA ATR(14).
2. Swing tespiti (swing_k=2, confirmed_idx = i + k; kronolojik havuza i - 1 anında girer).
3. Likidite süpürmesi (Sweep, ≤ 36 mum): fitil kırar, gövde içeride kapanır.
4. CHoCH (≤ 8 mum, sweep mumu dahil): yalnızca süpürülen swing sonrasında oluşan ve
   s.idx + 1 .. b_idx - 1 arasında gövdeyle kırılmamış en son karşı pivot (cands[-1]).
5. Zorunlu Bacak FVG (≥ 0.3 × atr[k], başlangıç k - 2 ≥ swp.idx).
6. Ekstrem geçersizlik kontrolü + Yapısal SL = sweep_ext ∓ 0.25 × ATR(14).
7. confirm (CHoCH son kapanmış mumda) veya retest (ilk temas FVG içinde) girişi +
   R bandı [1.0, 4.5] × ATR + puan kırılımı 0 / 40 / 60 / 85 (eşik ≥ 75).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Sequence

from pydantic import BaseModel, Field

from app.backend.common.types import Direction, OHLCVBar, StrategyDecision
from app.backend.engine.smc_causal import calculate_atr
from app.backend.strategies.base import (
    BaseStrategy,
    StrategyContext,
    empty_overlays,
    make_layer_meta,
)

SWEEP_WEIGHTS = {"sweep_choch": 40, "confirm": 20, "r_band": 25}


class SinyalciMumcuSweepParams(BaseModel):
    swing_k: int = Field(
        default=2,
        ge=1,
        le=10,
        title="Swing Penceresi (swing_k)",
        description="Onaylı swing için sol/sağ mum sayısı (canlı varsayılan: 2)",
    )
    sweep_lookback_bars: int = Field(
        default=36,
        ge=10,
        le=120,
        title="Sweep Bakış Penceresi",
        description="Süpürülecek swing'in en fazla kaç mum geride olabileceği (canlı: 36)",
    )
    choch_window_bars: int = Field(
        default=8,
        ge=1,
        le=30,
        title="CHoCH Penceresi (Mum)",
        description="Sweep sonrası CHoCH kırılımının gerçekleşmesi gereken azami mum (canlı: 8)",
    )
    max_setup_age_bars: int = Field(
        default=12,
        ge=2,
        le=48,
        title="Süpürme Ömrü (Mum)",
        description="Sweep mumundan sonra kurulumun geçerli kalma ömrü (canlı: 12)",
    )
    fvg_min_gap_atr: float = Field(
        default=0.3,
        ge=0.05,
        le=2.0,
        title="Min Bacak FVG (ATR)",
        description="Zorunlu bacak FVG boşluğunun minimum ATR(14) oranı (canlı: 0.3)",
    )
    sl_buffer_atr: float = Field(
        default=0.25,
        ge=0.05,
        le=2.0,
        title="SL Tamponu (ATR)",
        description="Sweep fitil ekstremi ötesine eklenen ATR tamponu (canlı: 0.25)",
    )
    r_min_atr: float = Field(
        default=1.0,
        ge=0.2,
        le=5.0,
        title="Min Risk (ATR)",
        description="İzin verilen minimum yapısal stop mesafesi (canlı: 1.0)",
    )
    r_max_atr: float = Field(
        default=4.5,
        ge=1.0,
        le=12.0,
        title="Max Risk (ATR)",
        description="İzin verilen maksimum yapısal stop mesafesi (canlı: 4.5)",
    )
    atr_period: int = Field(
        default=14,
        ge=5,
        le=50,
        title="ATR Periyodu",
        description="True Range hareketli ortalama periyodu (canlı: 14)",
    )
    min_bars: int = Field(
        default=40,
        ge=20,
        le=120,
        title="Min Kapanmış Mum",
        description="Kurulum değerlendirmesi için gereken minimum mum sayısı (canlı: 40)",
    )
    entry_mode: Literal["confirm", "retest"] = Field(
        default="confirm",
        title="Giriş Modu",
        description="confirm: CHoCH kapanış mumu (canlı); retest: ilk temas bacak FVG içinde",
    )


@dataclass(frozen=True)
class SmSwing:
    kind: Literal["H", "L"]
    idx: int
    confirmed_idx: int
    price: float
    timestamp: datetime


@dataclass(frozen=True)
class SmSweep:
    direction: Literal["BULL", "BEAR"]
    idx: int
    sw_idx: int
    swept_level: float
    extreme: float
    timestamp: datetime


@dataclass(frozen=True)
class SmSetup:
    direction: Literal["BULL", "BEAR"]
    sweep_idx: int
    sw_idx: int
    swept_level: float
    swept_swing_time: datetime
    choch_idx: int
    choch_level: float
    choch_ref_time: datetime
    sweep_time: datetime
    sweep_extreme: float
    fvg_start_idx: int
    fvg_end_idx: int
    fvg_bottom: float
    fvg_top: float
    fvg_gap: float
    atr14: float
    sl: float


@dataclass(frozen=True)
class SmEvalResult:
    code: str | None
    direction: Direction
    sl: float | None
    atr14: float
    fvg_bottom: float | None
    fvg_top: float | None
    zone_time: datetime | None
    reason: str
    setup: SmSetup | None


def sm_swings(bars: Sequence[OHLCVBar], k: int = 2) -> list[SmSwing]:
    """src/smc/sweep_reversal.py::swings ile birebir aynı fraktal swing tespiti."""
    n = len(bars)
    if n < 2 * k + 1:
        return []
    out: list[SmSwing] = []
    for i in range(k, n - k):
        hi, lo = bars[i].high, bars[i].low
        is_h = all(hi > bars[i - j].high and hi >= bars[i + j].high for j in range(1, k + 1))
        is_l = all(lo < bars[i - j].low and lo <= bars[i + j].low for j in range(1, k + 1))
        if is_h:
            out.append(SmSwing("H", i, i + k, hi, bars[i].timestamp))
        if is_l:
            out.append(SmSwing("L", i, i + k, lo, bars[i].timestamp))
    return out


def sm_detect_sweeps(
    bars: Sequence[OHLCVBar],
    sw_list: Sequence[SmSwing],
    max_lookback: int = 36,
) -> list[SmSweep]:
    """src/smc/sweep_reversal.py::detect_sweeps ile birebir önek-eşdeğer süpürme tespiti."""
    by_conf: dict[int, list[SmSwing]] = {}
    for s in sw_list:
        by_conf.setdefault(s.confirmed_idx, []).append(s)

    intact_h: list[SmSwing] = []
    intact_l: list[SmSwing] = []
    out: list[SmSweep] = []

    for i, b in enumerate(bars):
        for s in by_conf.get(i - 1, []):
            if s.kind == "H":
                intact_h.append(s)
            else:
                intact_l.append(s)

        keep_h: list[SmSwing] = []
        for sh in intact_h:
            if b.close > sh.price:
                continue
            if b.high > sh.price and b.close < sh.price and (i - sh.idx) <= max_lookback:
                out.append(SmSweep("BEAR", i, sh.idx, sh.price, b.high, b.timestamp))
                continue
            keep_h.append(sh)
        intact_h = keep_h

        keep_l: list[SmSwing] = []
        for sl in intact_l:
            if b.close < sl.price:
                continue
            if b.low < sl.price and b.close > sl.price and (i - sl.idx) <= max_lookback:
                out.append(SmSweep("BULL", i, sl.idx, sl.price, b.low, b.timestamp))
                continue
            keep_l.append(sl)
        intact_l = keep_l

    return out


def _is_swing_broken_before(
    bars: Sequence[OHLCVBar],
    sw: SmSwing,
    before_idx: int,
    want: Literal["BULL", "BEAR"],
) -> bool:
    for m in range(sw.idx + 1, before_idx):
        if want == "BULL" and bars[m].close > sw.price:
            return True
        if want == "BEAR" and bars[m].close < sw.price:
            return True
    return False


def sm_find_leg_fvg(
    bars: Sequence[OHLCVBar],
    atrs: Sequence[float],
    start_idx: int,
    end_idx: int,
    direction: Literal["BULL", "BEAR"],
    min_gap_atr: float,
) -> tuple[int, int, float, float, float] | None:
    """(k-2, k, bottom, top, gap) — sweep_reversal._find_leg_fvg ile birebir."""
    lo_i = max(2, start_idx + 2)
    for k in range(end_idx, lo_i - 1, -1):
        a = atrs[k] or (bars[k].high - bars[k].low)
        if direction == "BULL":
            if bars[k].low > bars[k - 2].high and bars[k - 1].close > bars[k - 2].high:
                gap = bars[k].low - bars[k - 2].high
                if gap >= min_gap_atr * a:
                    return (k - 2, k, bars[k - 2].high, bars[k].low, gap)
        else:
            if bars[k].high < bars[k - 2].low and bars[k - 1].close < bars[k - 2].low:
                gap = bars[k - 2].low - bars[k].high
                if gap >= min_gap_atr * a:
                    return (k - 2, k, bars[k].high, bars[k - 2].low, gap)
    return None


def sm_nearest_opposing_liquidity(
    bars: Sequence[OHLCVBar],
    sw_list: Sequence[SmSwing],
    direction: Literal["BULL", "BEAR"],
    ref_price: float,
    atr_now: float,
) -> dict[str, Any] | None:
    """sweep_anatomy.nearest_opposing_liquidity ile uyumlu ön karşıt likidite engeli."""
    if not bars or ref_price <= 0:
        return None
    want_buy = direction == "BULL"
    cands: list[SmSwing] = []
    for sw in sw_list:
        after = bars[sw.idx + 1 :]
        if want_buy and sw.kind == "H" and sw.price > ref_price:
            if not any(b.high > sw.price for b in after):
                cands.append(sw)
        elif (not want_buy) and sw.kind == "L" and sw.price < ref_price:
            if not any(b.low < sw.price for b in after):
                cands.append(sw)
    if not cands:
        return None
    target = min(cands, key=lambda s: s.price - ref_price) if want_buy else max(cands, key=lambda s: s.price)
    dist = abs(target.price - ref_price)
    return {
        "kind": "BSL" if want_buy else "SSL",
        "price": float(target.price),
        "timestamp": target.timestamp,
        "distance": dist,
        "distance_atr": round(dist / atr_now, 2) if atr_now > 0 else None,
        "bars_ago": len(bars) - 1 - target.idx,
    }


def sm_find_setup(bars: Sequence[OHLCVBar], p: SinyalciMumcuSweepParams) -> SmSetup | None:
    """src/smc/sweep_reversal.py::find_setup ile birebir."""
    n = len(bars)
    if n < p.min_bars:
        return None
    atrs = calculate_atr(list(bars), period=p.atr_period)
    sw_list = sm_swings(bars, p.swing_k)
    sweeps = sm_detect_sweeps(bars, sw_list, p.sweep_lookback_bars)
    if not sweeps:
        return None

    sw_by_idx = {(s.idx, s.kind): s for s in sw_list}

    for swp in reversed(sweeps):
        if (n - 1 - swp.idx) > p.max_setup_age_bars:
            break
        want = swp.direction
        opp_kind: Literal["H", "L"] = "H" if want == "BULL" else "L"
        max_b = min(n - 1, swp.idx + p.choch_window_bars)
        choch_idx: int | None = None
        choch_level: float | None = None
        choch_ref: SmSwing | None = None

        for b_idx in range(swp.idx, max_b + 1):
            cands = [
                s
                for s in sw_list
                if s.kind == opp_kind
                and s.confirmed_idx < b_idx
                and swp.sw_idx < s.idx < swp.idx
                and not _is_swing_broken_before(bars, s, b_idx, want)
            ]
            if not cands:
                continue
            ref = cands[-1]
            if (want == "BULL" and bars[b_idx].close > ref.price) or (
                want == "BEAR" and bars[b_idx].close < ref.price
            ):
                choch_idx = b_idx
                choch_level = ref.price
                choch_ref = ref
                break

        if choch_idx is None or choch_level is None or choch_ref is None:
            continue

        fvg_info = sm_find_leg_fvg(bars, atrs, swp.idx, choch_idx, want, p.fvg_min_gap_atr)
        if fvg_info is None:
            continue

        sweep_ext = (
            min(bars[j].low for j in range(swp.idx, choch_idx + 1))
            if want == "BULL"
            else max(bars[j].high for j in range(swp.idx, choch_idx + 1))
        )
        invalid = any(
            (bars[j].close < sweep_ext) if want == "BULL" else (bars[j].close > sweep_ext)
            for j in range(choch_idx + 1, n)
        )
        if invalid:
            continue

        atr_now = float(atrs[-1])
        sl = (
            (sweep_ext - p.sl_buffer_atr * atr_now)
            if want == "BULL"
            else (sweep_ext + p.sl_buffer_atr * atr_now)
        )
        swept_kind: Literal["H", "L"] = "L" if want == "BULL" else "H"
        swept_sw = sw_by_idx.get((swp.sw_idx, swept_kind))
        return SmSetup(
            direction=want,
            sweep_idx=swp.idx,
            sw_idx=swp.sw_idx,
            swept_level=swp.swept_level,
            swept_swing_time=swept_sw.timestamp if swept_sw else swp.timestamp,
            choch_idx=choch_idx,
            choch_level=choch_level,
            choch_ref_time=choch_ref.timestamp,
            sweep_time=swp.timestamp,
            sweep_extreme=sweep_ext,
            fvg_start_idx=fvg_info[0],
            fvg_end_idx=fvg_info[1],
            fvg_bottom=fvg_info[2],
            fvg_top=fvg_info[3],
            fvg_gap=fvg_info[4],
            atr14=atr_now,
            sl=sl,
        )
    return None


def sm_evaluate(
    bars: Sequence[OHLCVBar],
    live_price: float,
    p: SinyalciMumcuSweepParams,
) -> SmEvalResult:
    """src/smc/sweep_reversal.py::evaluate ile birebir."""
    if len(bars) < p.min_bars or live_price <= 0:
        return SmEvalResult("NO_DATA", Direction.NONE, None, 0.0, None, None, None, "Yetersiz veri", None)

    setup = sm_find_setup(bars, p)
    if setup is None:
        atr_now = float(calculate_atr(list(bars), period=p.atr_period)[-1])
        return SmEvalResult(
            "NO_ZONE",
            Direction.NONE,
            None,
            atr_now,
            None,
            None,
            None,
            "Sweep+CHoCH kurulumu yok",
            None,
        )

    n = len(bars)
    if p.entry_mode == "confirm":
        if setup.choch_idx != n - 1:
            return SmEvalResult(
                "WAIT_ZONE",
                Direction.NONE,
                setup.sl,
                setup.atr14,
                setup.fvg_bottom,
                setup.fvg_top,
                setup.sweep_time,
                "CHoCH teyit mumu kapandı/eski",
                setup,
            )
    else:
        touched = any(
            bars[j].low <= setup.fvg_top and bars[j].high >= setup.fvg_bottom
            for j in range(setup.choch_idx + 1, n)
        )
        if touched or not (setup.fvg_bottom <= live_price <= setup.fvg_top):
            return SmEvalResult(
                "WAIT_ZONE",
                Direction.NONE,
                setup.sl,
                setup.atr14,
                setup.fvg_bottom,
                setup.fvg_top,
                setup.sweep_time,
                "Dönüş FVG bölgesi bekleniyor",
                setup,
            )

    r_dist = abs(live_price - setup.sl)
    if (
        setup.atr14 <= 0
        or r_dist < p.r_min_atr * setup.atr14
        or r_dist > p.r_max_atr * setup.atr14
    ):
        return SmEvalResult(
            "R_BAND",
            Direction.NONE,
            setup.sl,
            setup.atr14,
            setup.fvg_bottom,
            setup.fvg_top,
            setup.sweep_time,
            "Stop mesafesi R bandı dışında",
            setup,
        )

    direction = Direction.BUY if setup.direction == "BULL" else Direction.SELL
    return SmEvalResult(
        None,
        direction,
        setup.sl,
        setup.atr14,
        setup.fvg_bottom,
        setup.fvg_top,
        setup.sweep_time,
        f"Sweep+CHoCH {direction.value} ({p.entry_mode})",
        setup,
    )


def _build_sm_chart_overlays(
    strategy_id: str,
    bars: Sequence[OHLCVBar],
    p: SinyalciMumcuSweepParams,
    sw_list: Sequence[SmSwing],
    setup: SmSetup | None,
    barrier: dict[str, Any] | None,
) -> dict[str, Any]:
    """Yalnızca Sinyalci Mumcu Paket A çekirdeğinin kendi göstergelerini standart ChartOverlays biçiminde üretir."""
    out = empty_overlays(strategy_id)
    if not bars:
        return out

    last_t = int(bars[-1].timestamp.timestamp())
    swings_out = [
        {
            "time": int(sw.timestamp.timestamp()),
            "price": round(float(sw.price), 6),
            "direction": "high" if sw.kind == "H" else "low",
            "label": "SH" if sw.kind == "H" else "SL",
        }
        for sw in sw_list[-24:]
    ]
    out["swings"] = swings_out

    if setup is not None:
        dir_str = "bullish" if setup.direction == "BULL" else "bearish"
        swept_t = int(setup.swept_swing_time.timestamp())
        swp_t = int(setup.sweep_time.timestamp())
        choch_ref_t = int(setup.choch_ref_time.timestamp())
        choch_t = int(bars[setup.choch_idx].timestamp.timestamp())
        fvg_start_t = int(bars[setup.fvg_start_idx].timestamp.timestamp())

        out["liquidity"].append(
            {
                "kind": "liquidity",
                "direction": dir_str,
                "start_time": swept_t,
                "end_time": swp_t,
                "price": round(setup.swept_level, 6),
                "swept": True,
                "label": "SSL Sweep" if setup.direction == "BULL" else "BSL Sweep",
                "role": "primary",
                "color": "#f59e0b",
                "line_style": "dashed",
                "line_width": 1.6,
            }
        )
        out["bos_choch"].append(
            {
                "kind": "choch",
                "direction": dir_str,
                "start_time": choch_ref_t,
                "end_time": choch_t,
                "price": round(setup.choch_level, 6),
                "label": "CHoCH+" if setup.direction == "BULL" else "CHoCH-",
                "role": "primary",
                "color": "#38bdf8",
                "line_style": "solid",
                "line_width": 1.8,
            }
        )
        out["fvgs"].append(
            {
                "kind": "fvg",
                "direction": dir_str,
                "start_time": fvg_start_t,
                "end_time": last_t,
                "top": round(setup.fvg_top, 6),
                "bottom": round(setup.fvg_bottom, 6),
                "mitigated": False,
                "label": "SM Bacak FVG",
                "role": "primary",
                "fill_color": "rgba(168, 85, 247, 0.22)" if setup.direction == "BULL" else "rgba(217, 70, 239, 0.22)",
                "border_color": "rgba(192, 132, 252, 0.95)" if setup.direction == "BULL" else "rgba(232, 121, 249, 0.95)",
                "line_style": "solid",
                "line_width": 1.6,
            }
        )
        out["markers"].append(
            {
                "time": swp_t,
                "position": "belowBar" if setup.direction == "BULL" else "aboveBar",
                "shape": "arrowUp" if setup.direction == "BULL" else "arrowDown",
                "color": "#22c55e" if setup.direction == "BULL" else "#ef4444",
                "text": "SWEEP",
            }
        )
        if barrier is not None:
            b_ts = int(barrier["timestamp"].timestamp())
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": "neutral",
                    "start_time": b_ts,
                    "end_time": last_t,
                    "price": round(float(barrier["price"]), 6),
                    "swept": False,
                    "label": f"Ön {barrier['kind']}",
                    "role": "context",
                    "color": "#94a3b8",
                    "line_style": "dotted",
                    "line_width": 1.2,
                }
            )
        out["suppress_setup_zone_box"] = True
    else:
        # Aktif setup yokken son birkaç süpürmeyi sade bağlam olarak göster
        recent_sweeps = sm_detect_sweeps(bars, sw_list, p.sweep_lookback_bars)[-3:]
        for swp in recent_sweeps:
            dir_str = "bullish" if swp.direction == "BULL" else "bearish"
            sw_ts = int(bars[swp.sw_idx].timestamp.timestamp())
            swp_t = int(swp.timestamp.timestamp())
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": sw_ts,
                    "end_time": swp_t,
                    "price": round(swp.swept_level, 6),
                    "swept": True,
                    "label": "SSL Sweep" if swp.direction == "BULL" else "BSL Sweep",
                    "role": "context",
                    "color": "rgba(250, 204, 21, 0.55)",
                    "line_style": "dashed",
                    "line_width": 1.0,
                }
            )
            out["markers"].append(
                {
                    "time": swp_t,
                    "position": "belowBar" if swp.direction == "BULL" else "aboveBar",
                    "shape": "arrowUp" if swp.direction == "BULL" else "arrowDown",
                    "color": "rgba(34, 197, 94, 0.65)" if swp.direction == "BULL" else "rgba(239, 68, 68, 0.65)",
                    "text": "SWP",
                }
            )

    out["layers_meta"] = [
        make_layer_meta("liquidity", "Sweep & Bariyer", default_visible=True, color="amber", count=len(out["liquidity"])),
        make_layer_meta("bos", "CHoCH", default_visible=True, color="blue", count=len(out["bos_choch"])),
        make_layer_meta("fvg", "SM Bacak FVG", default_visible=True, color="purple", count=len(out["fvgs"])),
        make_layer_meta("markers", "SWEEP Oku", default_visible=True, color="emerald", count=len(out["markers"])),
        make_layer_meta("swings", f"Swing k={p.swing_k}", default_visible=False, color="rose", count=len(out["swings"])),
    ]
    return out


class SinyalciMumcuSweepChochStrategy(BaseStrategy):
    id = "sinyalci_mumcu_sweep_choch"
    name = "Sinyalci Mumcu — Sweep + CHoCH (Canlı)"
    description = (
        "fvg.atolyehanem.com canlı etkin stratejisinin (Paket A / 07.12.2026) birebir portu: "
        "kapanmış H1 mumları, önek-eşdeğer Sweep + CHoCH + zorunlu bacak FVG (≥0.3 ATR), "
        "fitil arkası yapısal SL (1.0–4.5 ATR) ve 0/40/60/85 puanlama."
    )
    category = "SMC Dönüş"
    recommended_timeframe = "1h"
    recommended_timeframes = ["1h"]
    required_indicators = ["swings", "liquidity_sweep", "choch", "fvg", "atr_14"]
    params_model = SinyalciMumcuSweepParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: SinyalciMumcuSweepParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)

        if n < p.min_bars:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=0,
                stage_code="NO_DATA",
                reason=f"NO_DATA: En az {p.min_bars} kapanmış mum gerekli (mevcut {n})",
                score_breakdown={"sweep_choch": 0, "confirm": 0, "r_band": 0},
                checklist=[{"step": "Kapanmış Mum Verisi", "ok": False, "detail": f"{n}/{p.min_bars} mum"}],
            )

        last_bar = bars[-1]
        live = ctx.live_price if ctx.live_price > 0 else last_bar.close

        ev = sm_evaluate(bars, live_price=live, p=p)
        bd = {
            "sweep_choch": SWEEP_WEIGHTS["sweep_choch"] if ev.code in (None, "WAIT_ZONE", "R_BAND") else 0,
            "confirm": SWEEP_WEIGHTS["confirm"] if ev.code in (None, "R_BAND") else 0,
            "r_band": SWEEP_WEIGHTS["r_band"] if ev.code is None else 0,
        }
        score = sum(bd.values())
        sw_list = sm_swings(bars, p.swing_k)

        if ev.setup is None:
            overlays = _build_sm_chart_overlays(self.id, bars, p, sw_list, None, None)
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=0,
                stage_code=ev.code or "NO_ZONE",
                reason=f"{ev.code or 'NO_ZONE'}: {ev.reason}",
                atr14=ev.atr14,
                bar_time=last_bar.timestamp,
                score_breakdown=bd,
                checklist=[
                    {"step": "Sweep + CHoCH + Bacak FVG", "ok": False, "detail": ev.reason},
                ],
                overlays=overlays,
            )

        st = ev.setup
        barrier = sm_nearest_opposing_liquidity(
            bars[: st.choch_idx + 1], sw_list, st.direction, live, st.atr14
        )
        overlays = _build_sm_chart_overlays(self.id, bars, p, sw_list, st, barrier)

        # Anatomi teşhis metrikleri (sweep_anatomy.py)
        risk_dist = abs(live - st.sl)
        sl_atr_ratio = round(risk_dist / st.atr14, 2) if st.atr14 > 0 else None
        chase_atr = 0.0
        if st.atr14 > 0:
            if st.direction == "BULL" and live > st.fvg_top:
                chase_atr = round((live - st.fvg_top) / st.atr14, 2)
            elif st.direction == "BEAR" and live < st.fvg_bottom:
                chase_atr = round((st.fvg_bottom - live) / st.atr14, 2)

        fvg_gap_atr = round(st.fvg_gap / st.atr14, 2) if st.atr14 > 0 else 0.0
        confirm_ok = ev.code in (None, "R_BAND")
        r_ok = ev.code is None

        checklist: list[dict[str, Any]] = [
            {
                "step": "1. Likidite Süpürmesi (Sweep)",
                "ok": True,
                "detail": f"{st.direction} @ {st.swept_level:.5g} (fitil {st.sweep_extreme:.5g})",
            },
            {
                "step": "2. CHoCH Kırılımı (Paket A)",
                "ok": True,
                "detail": f"CHoCH @ {st.choch_level:.5g} (+{st.choch_idx - st.sweep_idx} mum)",
            },
            {
                "step": "3. Zorunlu Bacak FVG",
                "ok": True,
                "detail": f"{st.fvg_bottom:.5g}–{st.fvg_top:.5g} ({fvg_gap_atr}×ATR)",
            },
            {
                "step": f"4. Giriş Teyidi ({p.entry_mode})",
                "ok": confirm_ok,
                "detail": "Hazır" if confirm_ok else ev.reason,
            },
            {
                "step": "5. Yapısal SL & R Bandı",
                "ok": r_ok,
                "detail": (
                    f"{sl_atr_ratio}×ATR (hedef {p.r_min_atr:g}–{p.r_max_atr:g}×ATR)"
                    if sl_atr_ratio is not None
                    else "ATR=0"
                ),
            },
        ]

        if chase_atr > 0:
            checklist.append(
                {
                    "step": "Teşhis · FVG Kayması",
                    "ok": chase_atr < 1.0,
                    "detail": f"+{chase_atr}×ATR FVG dışı",
                }
            )
        if barrier is not None and risk_dist > 0:
            sign_b = 1.0 if st.direction == "BULL" else -1.0
            tp1_est = live + sign_b * risk_dist * ctx.tp_r_multiple
            bp = float(barrier["price"])
            between = (live < bp < tp1_est) if st.direction == "BULL" else (tp1_est < bp < live)
            if between:
                barrier_r = round(abs(bp - live) / risk_dist, 2)
                checklist.append(
                    {
                        "step": f"Teşhis · Ön {barrier['kind']} Bariyeri",
                        "ok": barrier_r >= 1.9,
                        "detail": f"{bp:.5g} ({barrier_r}R mesafede)",
                    }
                )

        if ev.code is not None:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=score,
                stage_code=ev.code,
                reason=f"{ev.code}: {ev.reason}",
                entry_price=live if ev.code == "R_BAND" else None,
                stop_loss=st.sl,
                atr14=st.atr14,
                bar_time=last_bar.timestamp,
                zone_top=st.fvg_top,
                zone_bottom=st.fvg_bottom,
                score_breakdown=bd,
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if ev.direction == Direction.BUY else -1.0
        tp1 = live + sign * risk_dist * ctx.tp_r_multiple
        tp2 = live + sign * risk_dist * max(4.0, ctx.tp_r_multiple * 2.0)
        swp_ts = int(st.sweep_time.timestamp())
        zkey = (
            f"{ctx.symbol}|{self.id}|{ev.direction.value}|{swp_ts}|"
            f"{round(st.fvg_top, 5)}|{round(st.fvg_bottom, 5)}"
        )

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=ev.direction,
            score=score,
            stage_code="READY",
            reason=ev.reason,
            entry_price=live,
            stop_loss=st.sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=st.atr14,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=st.fvg_top,
            zone_bottom=st.fvg_bottom,
            score_breakdown=bd,
            checklist=checklist,
            overlays=overlays,
        )

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        if isinstance(decision.overlays, dict) and decision.overlays.get("layers_meta"):
            return dict(decision.overlays)
        p: SinyalciMumcuSweepParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        if len(bars) < p.min_bars:
            out = empty_overlays(self.id)
            out["layers_meta"] = [
                make_layer_meta("liquidity", "Sweep & Bariyer", default_visible=True, color="amber", count=0),
                make_layer_meta("bos", "CHoCH", default_visible=True, color="blue", count=0),
                make_layer_meta("fvg", "SM Bacak FVG", default_visible=True, color="purple", count=0),
                make_layer_meta("markers", "SWEEP Oku", default_visible=True, color="emerald", count=0),
                make_layer_meta("swings", f"Swing k={p.swing_k}", default_visible=False, color="rose", count=0),
            ]
            return out
        live = ctx.live_price if ctx.live_price > 0 else bars[-1].close
        ev = sm_evaluate(bars, live_price=live, p=p)
        sw_list = sm_swings(bars, p.swing_k)
        barrier = (
            sm_nearest_opposing_liquidity(bars[: ev.setup.choch_idx + 1], sw_list, ev.setup.direction, live, ev.setup.atr14)
            if ev.setup is not None
            else None
        )
        return _build_sm_chart_overlays(self.id, bars, p, sw_list, ev.setup, barrier)
