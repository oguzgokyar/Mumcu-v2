"""Strateji: Sweep + CISD Retest (ICT / SMC Likidite Süpürmesi + CISD OB Retest & Dış Likidite Hedefi).

Tamamen nedensel (sıfır look-ahead, önek-eşdeğer) kronolojik algoritma:
1. Fraktal Swing tespiti (swing_k mum gecikmeli onay: confirmed_idx = idx + swing_k).
2. İç Likidite Süpürmesi (BSL / SSL Sweep / Judas Swing): onaylı swing aşılır, mum kapanışı
   izin verilen aşım (sweep_max_overshoot_atr) içinde kalır.
3. Gerçek ICT CISD (Change in State of Delivery) & Order Block Onayı:
   - Likiditeye fiyatı taşıyan karşıt renkli teslimat mumu (BEAR için yükseliş close > open,
     BULL için düşüş close < open) tespit edilir.
   - Süpürmeyi izleyen <= cisd_window_bars içinde ters yönlü gövdeli mum bu teslimat mumunun
     eşik seviyesini (wick: alt/üst fitil veya body: gövde açılışı) ve süpürülen swing'i
     kapanışla kırar.
4. Giriş Tetiği & Tükenme Koruması:
   - retest (varsayılan): fiyat hedefe/uzağa (> max_pre_retest_run_atr) kaçıp tükenmeden önce
     kırılan OB/CISD eşiğine yapılan ilk geri çekilme veya fitil reddi.
   - cisd_confirm: doğrudan CISD onay mumunun kapanışı.
   - Opsiyonel Nedensel Trend Filtresi (trend_sma_period: 0 = kapalı, varsayılan 50 = SMA yön uyumu).
5. Yapısal SL, BOS İz Süren Stop & Dış Likidite Hedefi (Draw on Liquidity):
   - SL = sweep ekstrem fitili ∓ sl_buffer_atr × ATR(14).
   - TP = karşı yöndeki kırılmamış dış Swing Low / High (SSL / BSL) likidite havuzu
     ([min_target_rr, max_target_rr] bandında en yakın dış havuz; yoksa global R:R çarpanı).
   - BOS Sonrası İz Süren Stop (Protected High / Low — kırılım mumunun ters fitili).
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

CISD_WEIGHTS = {
    "sweep": 25,
    "cisd_ob": 30,
    "retest": 15,
    "r_band": 10,
    "liquidity_dol": 10,
}


class SweepCisdRetestParams(BaseModel):
    swing_k: int = Field(
        default=2,
        ge=1,
        le=10,
        title="Swing K",
        description="Onaylı swing için sol/sağ mum sayısı (confirmed_idx = idx + k)",
    )
    sweep_lookback_bars: int = Field(
        default=36,
        ge=8,
        le=120,
        title="Sweep Bakış Penceresi",
        description="Süpürülecek onaylı swing'in en fazla kaç mum geride olabileceği",
    )
    sweep_max_overshoot_atr: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        title="Sweep Gövde Esnekliği (ATR)",
        description="Süpürme mumunun swing ötesinde kapanabileceği azami ATR oranı (0 = yalnız saf fitil)",
    )
    cisd_window_bars: int = Field(
        default=3,
        ge=1,
        le=10,
        title="CISD Penceresi (Mum)",
        description="Sweep mumundan sonra CISD kırılımının gerçekleşmesi gereken azami mum sayısı",
    )
    cisd_level_mode: Literal["wick", "body"] = Field(
        default="wick",
        title="CISD / OB Eşik Tipi",
        description="wick: teslimat mumunun karşı fitil ucu (OB Low/High); body: gövde açılışı",
    )
    entry_mode: Literal["retest", "cisd_confirm"] = Field(
        default="retest",
        title="Giriş Modu",
        description="retest: kırılan OB/CISD eşiğine ilk geri çekilme; cisd_confirm: CISD kapanışı",
    )
    retest_window_bars: int = Field(
        default=6,
        ge=1,
        le=24,
        title="Retest Ömrü (Mum)",
        description="CISD onayından sonra retest girişinin bekleneceği azami mum sayısı",
    )
    zone_pad_atr: float = Field(
        default=0.08,
        ge=0.0,
        le=0.8,
        title="Retest Temas Toleransı (ATR)",
        description="OB/CISD eşiğine fitil veya canlı fiyat yaklaşma toleransı",
    )
    max_retest_drift_atr: float = Field(
        default=0.85,
        ge=0.1,
        le=2.5,
        title="Max Retest Uzaklaşma (ATR)",
        description="Fitil retest mumunun kapanışta CISD eşiğinden en fazla uzaklaşabileceği ATR mesafesi",
    )
    max_pre_retest_run_atr: float = Field(
        default=2.4,
        ge=0.8,
        le=6.0,
        title="Retest Öncesi Tükenme Sınırı (ATR)",
        description="Retest gerçekleşmeden fiyat CISD eşiğinden bu kadar ATR uzaklaşırsa kurulum tükenmiş sayılır",
    )
    trend_sma_period: int = Field(
        default=50,
        ge=0,
        le=200,
        title="Trend SMA Filtresi (0=Kapalı)",
        description="0 ise her iki yöne açık; >0 ise yalnızca SMA trend yönündeki kurulumları işleme alır",
    )
    sl_buffer_atr: float = Field(
        default=0.10,
        ge=0.02,
        le=1.5,
        title="SL Tamponu (ATR)",
        description="Süpürme fitil ekstremi arkasına eklenen ATR(14) tamponu",
    )
    target_mode: Literal["liquidity", "rr"] = Field(
        default="liquidity",
        title="TP Hedef Modu",
        description="liquidity: dış Swing Low/High (SSL/BSL) likidite havuzu; rr: sabit R:R çarpanı",
    )
    target_lookback_bars: int = Field(
        default=120,
        ge=20,
        le=300,
        title="Hedef Likidite Penceresi (Mum)",
        description="Dış SSL/BSL likidite havuzu aranacak geriye dönük mum sayısı",
    )
    min_target_rr: float = Field(
        default=1.8,
        ge=1.0,
        le=6.0,
        title="Min Likidite Hedefi (R)",
        description="İç dipleri/tepeleri atlayıp ana dış likiditeyi seçmek için gereken minimum R:R",
    )
    max_target_rr: float = Field(
        default=5.0,
        ge=1.5,
        le=12.0,
        title="Max Likidite Hedefi (R)",
        description="Likidite hedefi için izin verilen üst R:R sınırı",
    )
    tp_buffer_atr: float = Field(
        default=0.08,
        ge=0.0,
        le=0.5,
        title="TP Likidite Tamponu (ATR)",
        description="Hedef SSL/BSL fitilinin hemen ötesine (süpürme noktasına) eklenen ATR payı",
    )
    r_min_atr: float = Field(
        default=0.4,
        ge=0.1,
        le=5.0,
        title="Min Risk (ATR)",
        description="İzin verilen minimum yapısal stop mesafesi",
    )
    r_max_atr: float = Field(
        default=4.0,
        ge=1.0,
        le=12.0,
        title="Max Risk (ATR)",
        description="İzin verilen maksimum yapısal stop mesafesi",
    )
    trail_on_bos: bool = Field(
        default=True,
        title="BOS Sonrası İz Süren Stop",
        description="Giriş sonrası birikim bandı taban/tavanı kırıldığında (BOS) kırılım mumunun ters fitiline stop taşır",
    )


@dataclass(frozen=True)
class CisdSwing:
    kind: Literal["H", "L"]
    idx: int
    confirmed_idx: int
    price: float
    timestamp: datetime


@dataclass(frozen=True)
class CisdSweep:
    direction: Literal["BULL", "BEAR"]
    idx: int
    sw_idx: int
    swept_level: float
    extreme: float
    timestamp: datetime


@dataclass(frozen=True)
class CisdSetup:
    direction: Literal["BULL", "BEAR"]
    sweep_idx: int
    sw_idx: int
    swept_level: float
    swept_swing_time: datetime
    sweep_time: datetime
    ob_idx: int
    ob_time: datetime
    cisd_idx: int
    cisd_time: datetime
    cisd_level: float
    sweep_extreme: float
    ob_bottom: float
    ob_top: float


@dataclass(frozen=True)
class CisdLiquidityTarget:
    kind: Literal["SSL", "BSL"]
    idx: int
    swing_price: float
    tp_price: float
    rr: float
    timestamp: datetime


def cisd_rolling_sma(bars: Sequence[OHLCVBar], period: int) -> list[float | None]:
    """Tamamen önek-eşdeğer (yalnızca son `period` kapanmış muma bağlı) nedensel SMA."""
    n = len(bars)
    if period <= 0 or n == 0:
        return [None] * n
    out: list[float | None] = [None] * n
    acc = 0.0
    for i, b in enumerate(bars):
        acc += float(b.close)
        if i >= period:
            acc -= float(bars[i - period].close)
        if i >= period - 1:
            out[i] = acc / period
    return out


def cisd_swings(bars: Sequence[OHLCVBar], k: int = 2) -> list[CisdSwing]:
    """Nedensel fraktal swing tespiti (confirmed_idx = i + k)."""
    n = len(bars)
    if n < 2 * k + 1:
        return []
    out: list[CisdSwing] = []
    for i in range(k, n - k):
        hi, lo = bars[i].high, bars[i].low
        is_h = all(hi > bars[i - j].high and hi >= bars[i + j].high for j in range(1, k + 1))
        is_l = all(lo < bars[i - j].low and lo <= bars[i + j].low for j in range(1, k + 1))
        if is_h:
            out.append(CisdSwing("H", i, i + k, hi, bars[i].timestamp))
        if is_l:
            out.append(CisdSwing("L", i, i + k, lo, bars[i].timestamp))
    return out


def cisd_detect_sweeps(
    bars: Sequence[OHLCVBar],
    sw_list: Sequence[CisdSwing],
    atrs: Sequence[float],
    p: SweepCisdRetestParams,
) -> list[CisdSweep]:
    """Önek-eşdeğer (sıfır look-ahead) likidite süpürmesi tespiti (bar başına tekilleştirilmiş)."""
    by_conf: dict[int, list[CisdSwing]] = {}
    for s in sw_list:
        by_conf.setdefault(s.confirmed_idx, []).append(s)

    intact_h: list[CisdSwing] = []
    intact_l: list[CisdSwing] = []
    out: list[CisdSweep] = []

    for i, b in enumerate(bars):
        for s in by_conf.get(i - 1, []):
            if s.kind == "H":
                intact_h.append(s)
            else:
                intact_l.append(s)

        atr_i = float(atrs[i]) if i < len(atrs) and atrs[i] > 0 else (b.high - b.low)
        overshoot = p.sweep_max_overshoot_atr * atr_i

        # BEAR (Buy-Side Liquidity Sweep)
        keep_h: list[CisdSwing] = []
        swept_h_candidates: list[CisdSwing] = []
        for sh in intact_h:
            if (i - sh.idx) > p.sweep_lookback_bars:
                continue
            if b.high > sh.price:
                if b.close <= sh.price + overshoot:
                    swept_h_candidates.append(sh)
                continue
            keep_h.append(sh)
        intact_h = keep_h
        if swept_h_candidates:
            best_sh = max(swept_h_candidates, key=lambda s: (s.price, s.idx))
            out.append(CisdSweep("BEAR", i, best_sh.idx, best_sh.price, b.high, b.timestamp))

        # BULL (Sell-Side Liquidity Sweep)
        keep_l: list[CisdSwing] = []
        swept_l_candidates: list[CisdSwing] = []
        for sl in intact_l:
            if (i - sl.idx) > p.sweep_lookback_bars:
                continue
            if b.low < sl.price:
                if b.close >= sl.price - overshoot:
                    swept_l_candidates.append(sl)
                continue
            keep_l.append(sl)
        intact_l = keep_l
        if swept_l_candidates:
            best_sl = min(swept_l_candidates, key=lambda s: (s.price, -s.idx))
            out.append(CisdSweep("BULL", i, best_sl.idx, best_sl.price, b.low, b.timestamp))

    return out


def _ob_cisd_level(bar: OHLCVBar, direction: Literal["BULL", "BEAR"], mode: Literal["wick", "body"]) -> float:
    if direction == "BEAR":
        return float(bar.low) if mode == "wick" else float(min(bar.open, bar.close))
    return float(bar.high) if mode == "wick" else float(max(bar.open, bar.close))


def _find_delivery_ob_index(
    bars: Sequence[OHLCVBar],
    swp: CisdSweep,
) -> int | None:
    """
    ICT CISD teslimat mumunu (BSL'e taşıyan son yükseliş mumu / SSL'e taşıyan son düşüş mumu) bulur.
    Likiditeye karşıt renkli bir teslimat bacağı yoksa None döndürür.
    """
    swp_bar = bars[swp.idx]
    lo_search = max(swp.sw_idx + 1, swp.idx - 2)
    if swp.direction == "BEAR":
        if swp_bar.close >= swp_bar.open:
            return swp.idx
        for k in range(swp.idx - 1, lo_search - 1, -1):
            if bars[k].close > bars[k].open:
                return k
        return None

    if swp_bar.close <= swp_bar.open:
        return swp.idx
    for k in range(swp.idx - 1, lo_search - 1, -1):
        if bars[k].close < bars[k].open:
            return k
    return None


def cisd_confirm_for_sweep(
    bars: Sequence[OHLCVBar],
    atrs: Sequence[float],
    swp: CisdSweep,
    sw_by_key: dict[tuple[int, str], CisdSwing],
    max_bar_idx: int,
    p: SweepCisdRetestParams,
) -> CisdSetup | None:
    """Tek bir sweep için nedensel ICT CISD + Order Block onayını bulur (yalnızca <= max_bar_idx mumlarıyla)."""
    n = min(len(bars), max_bar_idx + 1)
    if swp.idx >= n:
        return None

    ob_idx = _find_delivery_ob_index(bars, swp)
    if ob_idx is None:
        return None

    ob_bar = bars[ob_idx]
    cisd_level = _ob_cisd_level(ob_bar, swp.direction, p.cisd_level_mode)
    swept_kind = "H" if swp.direction == "BEAR" else "L"
    swept_sw = sw_by_key.get((swp.sw_idx, swept_kind))
    swept_time = swept_sw.timestamp if swept_sw is not None else swp.timestamp

    # Eğer teslimat mumu sweep'ten önceyse (ob_idx < swp.idx), sweep mumunun kendisi de CISD kırmış olabilir
    start_c = swp.idx if ob_idx < swp.idx else swp.idx + 1
    end_c = min(n - 1, swp.idx + p.cisd_window_bars)

    if swp.direction == "BEAR":
        running_ext = max(bars[m].high for m in range(ob_idx, swp.idx + 1))
        for c_idx in range(start_c, end_c + 1):
            cb = bars[c_idx]
            if cb.high > running_ext:
                running_ext = cb.high
            atr_c = float(atrs[c_idx]) if c_idx < len(atrs) and atrs[c_idx] > 0 else (cb.high - cb.low)
            if c_idx > swp.idx and cb.close > swp.swept_level + p.sweep_max_overshoot_atr * atr_c:
                # Yukarı yönlü gerçek kırılım (breakout) oldu, sweep iptal
                return None
            if cb.close < cb.open and cb.close < cisd_level and cb.close < swp.swept_level:
                if running_ext <= cisd_level:
                    return None
                return CisdSetup(
                    direction="BEAR",
                    sweep_idx=swp.idx,
                    sw_idx=swp.sw_idx,
                    swept_level=swp.swept_level,
                    swept_swing_time=swept_time,
                    sweep_time=swp.timestamp,
                    ob_idx=ob_idx,
                    ob_time=ob_bar.timestamp,
                    cisd_idx=c_idx,
                    cisd_time=cb.timestamp,
                    cisd_level=cisd_level,
                    sweep_extreme=running_ext,
                    ob_bottom=cisd_level,
                    ob_top=running_ext,
                )
        return None

    running_ext = min(bars[m].low for m in range(ob_idx, swp.idx + 1))
    for c_idx in range(start_c, end_c + 1):
        cb = bars[c_idx]
        if cb.low < running_ext:
            running_ext = cb.low
        atr_c = float(atrs[c_idx]) if c_idx < len(atrs) and atrs[c_idx] > 0 else (cb.high - cb.low)
        if c_idx > swp.idx and cb.close < swp.swept_level - p.sweep_max_overshoot_atr * atr_c:
            return None
        if cb.close > cb.open and cb.close > cisd_level and cb.close > swp.swept_level:
            if running_ext >= cisd_level:
                return None
            return CisdSetup(
                direction="BULL",
                sweep_idx=swp.idx,
                sw_idx=swp.sw_idx,
                swept_level=swp.swept_level,
                swept_swing_time=swept_time,
                sweep_time=swp.timestamp,
                ob_idx=ob_idx,
                ob_time=ob_bar.timestamp,
                cisd_idx=c_idx,
                cisd_time=cb.timestamp,
                cisd_level=cisd_level,
                sweep_extreme=running_ext,
                ob_bottom=running_ext,
                ob_top=cisd_level,
            )
    return None


def cisd_is_pre_retest_exhausted(
    bar: OHLCVBar,
    setup: CisdSetup,
    atr_bar: float,
    p: SweepCisdRetestParams,
) -> bool:
    """Fiyat henüz retest yapmadan hedefe/uzağa kaçtıysa (tükenmiş itki) True döndürür."""
    eff_atr = atr_bar if atr_bar > 0 else abs(setup.ob_top - setup.ob_bottom)
    max_run = p.max_pre_retest_run_atr * eff_atr
    if max_run <= 0:
        return False
    if setup.direction == "BEAR":
        return (setup.cisd_level - bar.low) > max_run
    return (bar.high - setup.cisd_level) > max_run


def cisd_find_external_target(
    bars: Sequence[OHLCVBar],
    sw_list: Sequence[CisdSwing],
    direction: Literal["BULL", "BEAR"],
    entry_price: float,
    risk_dist: float,
    atr_now: float,
    at_idx: int,
    p: SweepCisdRetestParams,
) -> CisdLiquidityTarget | None:
    """
    [min_target_rr, max_target_rr] bandında kırılmamış en yakın dış Swing Low (SSL) /
    Swing High (BSL) likidite havuzunu nedensel olarak bulur.
    """
    if risk_dist <= 0 or entry_price <= 0 or p.target_mode != "liquidity":
        return None

    tp_buf = p.tp_buffer_atr * atr_now if atr_now > 0 else 0.0
    cands: list[CisdLiquidityTarget] = []

    for sw in sw_list:
        if sw.confirmed_idx > at_idx or (at_idx - sw.idx) > p.target_lookback_bars:
            continue
        if direction == "BEAR" and sw.kind == "L" and sw.price < entry_price:
            if any(bars[m].low < sw.price for m in range(sw.idx + 1, at_idx + 1)):
                continue
            tp_px = sw.price - tp_buf
            rr = (entry_price - tp_px) / risk_dist
            if p.min_target_rr <= rr <= p.max_target_rr:
                cands.append(CisdLiquidityTarget("SSL", sw.idx, sw.price, tp_px, rr, sw.timestamp))
        elif direction == "BULL" and sw.kind == "H" and sw.price > entry_price:
            if any(bars[m].high > sw.price for m in range(sw.idx + 1, at_idx + 1)):
                continue
            tp_px = sw.price + tp_buf
            rr = (tp_px - entry_price) / risk_dist
            if p.min_target_rr <= rr <= p.max_target_rr:
                cands.append(CisdLiquidityTarget("BSL", sw.idx, sw.price, tp_px, rr, sw.timestamp))

    if not cands:
        return None
    return min(cands, key=lambda t: t.rr)


def cisd_find_bos_protected_trail(
    bars: Sequence[OHLCVBar],
    sw_list: Sequence[CisdSwing],
    setup: CisdSetup,
    at_idx: int,
) -> tuple[int, float, float] | None:
    """
    CISD sonrasında son 24 mumluk birikim aralığının ana taban/tavan swing'ini gövdeyle kıran
    ilk BOS impuls mumunu ve onun korunan ters fitilini (Protected High / Low — 2. mor ışın) döndürür:
    (bos_bar_idx, broken_internal_swing_price, protected_wick_price).
    """
    want_opp = "L" if setup.direction == "BEAR" else "H"
    internal_cands = [
        s
        for s in sw_list
        if s.kind == want_opp
        and s.confirmed_idx <= setup.cisd_idx
        and (setup.cisd_idx - s.idx) <= 24
    ]
    valid_int: list[CisdSwing] = []
    for s in internal_cands:
        if setup.direction == "BEAR":
            if s.price < bars[setup.cisd_idx].close and not any(
                bars[m].close < s.price for m in range(s.idx + 1, setup.cisd_idx + 1)
            ):
                valid_int.append(s)
        else:
            if s.price > bars[setup.cisd_idx].close and not any(
                bars[m].close > s.price for m in range(s.idx + 1, setup.cisd_idx + 1)
            ):
                valid_int.append(s)

    if not valid_int:
        return None

    ref_sw = (
        min(valid_int, key=lambda s: s.price)
        if setup.direction == "BEAR"
        else max(valid_int, key=lambda s: s.price)
    )

    for b_idx in range(setup.cisd_idx + 1, min(len(bars), at_idx + 1)):
        b = bars[b_idx]
        if setup.direction == "BEAR" and b.close < ref_sw.price:
            if b.high < setup.sweep_extreme:
                return (b_idx, ref_sw.price, float(b.high))
            return None
        if setup.direction == "BULL" and b.close > ref_sw.price:
            if b.low > setup.sweep_extreme:
                return (b_idx, ref_sw.price, float(b.low))
            return None
    return None


def _bar_touched_ob(
    bar: OHLCVBar,
    setup: CisdSetup,
    pad: float,
) -> bool:
    if setup.direction == "BEAR":
        return bar.high >= (setup.cisd_level - pad)
    return bar.low <= (setup.cisd_level + pad)


def cisd_find_active_setup(
    bars: Sequence[OHLCVBar],
    atrs: Sequence[float],
    sw_list: Sequence[CisdSwing],
    sweeps: Sequence[CisdSweep],
    p: SweepCisdRetestParams,
) -> CisdSetup | None:
    """Son kapanmış bar itibarıyla geçerli (süresi dolmamış ve sweep ekstremi bozulmamış) en güncel CISD kurulumu."""
    n = len(bars)
    if n < 40 or not sweeps:
        return None
    last_idx = n - 1
    max_age_after_cisd = max(p.retest_window_bars, 1)
    sw_by_key = {(s.idx, s.kind): s for s in sw_list}

    confirmed_setups: list[CisdSetup] = []
    for swp in sweeps:
        if (last_idx - swp.idx) > (p.cisd_window_bars + max_age_after_cisd + 4):
            continue
        st = cisd_confirm_for_sweep(bars, atrs, swp, sw_by_key, last_idx, p)
        if st is None:
            continue
        if (last_idx - st.cisd_idx) > max_age_after_cisd:
            continue
        # CISD mumunun kendisinde tükenme (ör. tek mumda zaten 3 ATR çakılma) kontrolü
        if p.entry_mode == "retest" and cisd_is_pre_retest_exhausted(
            bars[st.cisd_idx], st, float(atrs[st.cisd_idx]), p
        ):
            continue
        # CISD sonrası sweep ekstremi aşılırsa kurulum geçersizleşir
        invalid = False
        touched_yet = False
        for m in range(st.cisd_idx + 1, n):
            bm = bars[m]
            if (st.direction == "BEAR" and bm.high > st.sweep_extreme) or (
                st.direction == "BULL" and bm.low < st.sweep_extreme
            ):
                invalid = True
                break
            if p.entry_mode == "retest" and m < last_idx:
                if _bar_touched_ob(bm, st, p.zone_pad_atr * float(atrs[m])):
                    touched_yet = True
                elif not touched_yet and cisd_is_pre_retest_exhausted(bm, st, float(atrs[m]), p):
                    invalid = True
                    break
        if invalid:
            continue
        confirmed_setups.append(st)

    if not confirmed_setups:
        return None
    confirmed_setups.sort(key=lambda s: (s.cisd_idx, s.sweep_idx))
    return confirmed_setups[-1]


def _build_cisd_overlays(
    strategy_id: str,
    bars: Sequence[OHLCVBar],
    atrs: Sequence[float],
    sma_vals: Sequence[float | None],
    p: SweepCisdRetestParams,
    sw_list: Sequence[CisdSwing],
    sweeps: Sequence[CisdSweep],
    setup: CisdSetup | None,
    liq_target: CisdLiquidityTarget | None,
    bos_trail: tuple[int, float, float] | None,
) -> dict[str, Any]:
    """Canlı Kokpit ve Backtest için stratejiye özgü 3 mor ışın + CISD OB görsel katmanlarını üretir."""
    out = empty_overlays(strategy_id)
    if not bars:
        return out

    last_idx = len(bars) - 1
    last_t = int(bars[last_idx].timestamp.timestamp())
    out["swings"] = [
        {
            "time": int(s.timestamp.timestamp()),
            "price": round(float(s.price), 6),
            "direction": "high" if s.kind == "H" else "low",
            "label": "SH" if s.kind == "H" else "SL",
        }
        for s in sw_list[-24:]
    ]

    if p.trend_sma_period > 0 and sma_vals:
        pts = [
            {"time": int(bars[idx].timestamp.timestamp()), "value": round(float(val), 6)}
            for idx, val in enumerate(sma_vals)
            if val is not None
        ]
        if len(pts) >= 2:
            out["indicator_lines"].append(
                {
                    "id": f"cisd_sma_{p.trend_sma_period}",
                    "label": f"Trend SMA({p.trend_sma_period})",
                    "color": "#38bdf8",
                    "lineWidth": 1,
                    "points": pts,
                }
            )

    # Aktif kurulum yoksa bile grafikte yakın bağlam için son onaylı (bozulmamış) kurulumu göster
    display_setup = setup
    if display_setup is None and sweeps:
        sw_by_key = {(s.idx, s.kind): s for s in sw_list}
        for swp in reversed(sweeps):
            if (last_idx - swp.idx) > (p.cisd_window_bars + p.retest_window_bars + 10):
                break
            cand = cisd_confirm_for_sweep(bars, atrs, swp, sw_by_key, last_idx, p)
            if cand is None:
                continue
            invalid = any(
                (bars[m].high > cand.sweep_extreme)
                if cand.direction == "BEAR"
                else (bars[m].low < cand.sweep_extreme)
                for m in range(cand.cisd_idx + 1, len(bars))
            )
            if not invalid:
                display_setup = cand
                break

    if display_setup is not None:
        st = display_setup
        dir_str = "bullish" if st.direction == "BULL" else "bearish"
        swept_t = int(st.swept_swing_time.timestamp())
        swp_t = int(st.sweep_time.timestamp())
        ob_t = int(st.ob_time.timestamp())

        # 1A. Süpürülen Swing Bağlantı Çizgisi (Swept Swing -> Sweep Mumu)
        out["liquidity"].append(
            {
                "kind": "liquidity",
                "direction": dir_str,
                "start_time": swept_t,
                "end_time": swp_t,
                "price": round(float(st.swept_level), 6),
                "swept": True,
                "label": "SSL Sweep" if st.direction == "BULL" else "BSL Sweep",
                "role": "primary",
                "color": "#f59e0b",
                "line_style": "dashed",
                "line_width": 1.5,
            }
        )

        # 1B. 1. Mor Işın — Sweep Fitil Ekstremi (Yapısal SL Referansı: Sweep Mumu -> Güncel Mum)
        if last_t > swp_t:
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": swp_t,
                    "end_time": last_t,
                    "price": round(float(st.sweep_extreme), 6),
                    "swept": False,
                    "label": "Sweep Dip (SL Ref)" if st.direction == "BULL" else "Sweep Tepe (SL Ref)",
                    "role": "primary",
                    "color": "#d946ef",
                    "line_style": "solid",
                    "line_width": 1.4,
                }
            )

        # 2. CISD Order Block Kutusu ([cisd_level, sweep_extreme])
        out["obs"].append(
            {
                "kind": "ob",
                "direction": dir_str,
                "start_time": ob_t,
                "end_time": last_t,
                "top": round(float(st.ob_top), 6),
                "bottom": round(float(st.ob_bottom), 6),
                "mitigated": False,
                "label": "CISD OB+" if st.direction == "BULL" else "CISD OB-",
                "role": "primary",
                "fill_color": "rgba(34, 197, 94, 0.16)" if st.direction == "BULL" else "rgba(244, 63, 94, 0.16)",
                "border_color": "rgba(74, 222, 128, 0.9)" if st.direction == "BULL" else "rgba(251, 113, 133, 0.9)",
                "line_style": "solid",
                "line_width": 1.5,
            }
        )

        # 3. CISD Kırılım & Giriş Eşiği Işını (ob_t -> last_t boyunca net görünür!)
        out["bos_choch"].append(
            {
                "kind": "choch",
                "direction": dir_str,
                "start_time": ob_t,
                "end_time": last_t,
                "price": round(float(st.cisd_level), 6),
                "label": "CISD+" if st.direction == "BULL" else "CISD-",
                "role": "primary",
                "color": "#38bdf8",
                "line_style": "solid",
                "line_width": 1.8,
            }
        )

        # 4. 2. Mor Işın — BOS Sonrası Korunan Tepe/Dip Işını (Trail SL)
        eff_trail = bos_trail or cisd_find_bos_protected_trail(bars, sw_list, st, last_idx)
        if eff_trail is not None:
            bos_b_idx, _brk_px, prot_px = eff_trail
            bos_t = int(bars[bos_b_idx].timestamp.timestamp())
            out["bos_choch"].append(
                {
                    "kind": "bos",
                    "direction": dir_str,
                    "start_time": bos_t,
                    "end_time": last_t,
                    "price": round(float(prot_px), 6),
                    "label": "Trail SL (BOS)",
                    "role": "primary",
                    "color": "#c084fc",
                    "line_style": "dashed",
                    "line_width": 1.6,
                }
            )

        # 5. 3. Mor Işın — Dış Likidite Hedefi Işını (Hedef SSL / BSL)
        eff_target = liq_target
        if eff_target is None and p.target_mode == "liquidity":
            atr_now = float(atrs[last_idx]) if atrs else 0.0
            ref_px = st.cisd_level
            sl_est = (
                st.sweep_extreme - p.sl_buffer_atr * atr_now
                if st.direction == "BULL"
                else st.sweep_extreme + p.sl_buffer_atr * atr_now
            )
            eff_target = cisd_find_external_target(
                bars,
                sw_list,
                st.direction,
                ref_px,
                abs(ref_px - sl_est),
                atr_now,
                last_idx,
                p,
            )
        if eff_target is not None:
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": int(eff_target.timestamp.timestamp()),
                    "end_time": last_t,
                    "price": round(float(eff_target.swing_price), 6),
                    "swept": False,
                    "label": f"Hedef {eff_target.kind} ({eff_target.rr:.1f}R)",
                    "role": "primary",
                    "color": "#a855f7",
                    "line_style": "solid",
                    "line_width": 1.6,
                }
            )

        out["markers"].append(
            {
                "time": swp_t,
                "position": "belowBar" if st.direction == "BULL" else "aboveBar",
                "shape": "arrowUp" if st.direction == "BULL" else "arrowDown",
                "color": "#22c55e" if st.direction == "BULL" else "#ef4444",
                "text": "SWEEP",
            }
        )
        out["suppress_setup_zone_box"] = True
    else:
        for swp in sweeps[-3:]:
            dir_str = "bullish" if swp.direction == "BULL" else "bearish"
            sw_t = int(bars[swp.sw_idx].timestamp.timestamp())
            swp_t = int(swp.timestamp.timestamp())
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": sw_t,
                    "end_time": swp_t,
                    "price": round(float(swp.swept_level), 6),
                    "swept": True,
                    "label": "SSL Sweep" if swp.direction == "BULL" else "BSL Sweep",
                    "role": "context",
                    "color": "rgba(192, 132, 252, 0.55)",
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

    meta = [
        make_layer_meta("ob", "CISD OB", default_visible=True, color="rose", count=len(out["obs"])),
        make_layer_meta("bos", "CISD & Trail", default_visible=True, color="blue", count=len(out["bos_choch"])),
        make_layer_meta("liquidity", "Sweep & Hedef DOL", default_visible=True, color="purple", count=len(out["liquidity"])),
        make_layer_meta("markers", "SWEEP Oku", default_visible=True, color="emerald", count=len(out["markers"])),
    ]
    if p.trend_sma_period > 0:
        meta.append(
            make_layer_meta(
                "indicators",
                f"SMA({p.trend_sma_period})",
                default_visible=False,
                color="sky",
                count=len(out["indicator_lines"]),
            )
        )
    meta.append(
        make_layer_meta("swings", f"Swing k={p.swing_k}", default_visible=False, color="amber", count=len(out["swings"]))
    )
    out["layers_meta"] = meta
    return out


class SweepCisdRetestStrategy(BaseStrategy):
    id = "sweep_cisd_retest"
    name = "Sweep + CISD Retest"
    description = (
        "İç likidite süpürmesi (BSL/SSL Sweep) ardından teslimat mumunun ters yönde gövdeyle "
        "kırılması (CISD / Order Block onayı), OB eşiğine ilk retest girişi ve dış likidite (SSL/BSL) hedefi."
    )
    category = "SMC Dönüş"
    recommended_timeframe = "15m"
    recommended_timeframes = ["15m", "5m", "1h"]
    required_indicators = ["swings", "liquidity_sweep", "cisd", "ob", "atr_14"]
    params_model = SweepCisdRetestParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: SweepCisdRetestParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)
        min_req = max(40, p.trend_sma_period)

        if n < min_req:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=0,
                stage_code="NO_DATA",
                reason=f"En az {min_req} kapanmış mum gerekli (mevcut {n})",
                checklist=[{"step": "Veri Yeterliliği", "ok": False, "detail": f"{n}/{min_req} mum"}],
            )

        atrs = calculate_atr(bars, period=14)
        sma_vals = cisd_rolling_sma(bars, p.trend_sma_period) if p.trend_sma_period > 0 else [None] * n
        atr_now = float(atrs[-1]) if atrs else 0.0
        sma_now = sma_vals[-1]
        last_idx = n - 1
        last_bar = bars[last_idx]
        live = ctx.live_price if ctx.live_price > 0 else last_bar.close

        sw_list = cisd_swings(bars, p.swing_k)
        sweeps = cisd_detect_sweeps(bars, sw_list, atrs, p)
        setup = cisd_find_active_setup(bars, atrs, sw_list, sweeps, p)

        if setup is None:
            overlays = _build_cisd_overlays(
                self.id, bars, atrs, sma_vals, p, sw_list, sweeps, None, None, None
            )
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=15 if sweeps else 0,
                stage_code="NO_ZONE",
                reason="Aktif Sweep + CISD kurulumu yok",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[
                    {
                        "step": "1. Likidite Süpürmesi (Sweep)",
                        "ok": len(sweeps) > 0,
                        "detail": f"Son pencerede {len(sweeps)} sweep" if sweeps else "Süpürme bekleniyor",
                    },
                    {
                        "step": "2. CISD / Order Block Kırılımı",
                        "ok": False,
                        "detail": "Aktif CISD onayı yok",
                    },
                ],
                overlays=overlays,
            )

        direction = Direction.BUY if setup.direction == "BULL" else Direction.SELL
        pad_now = p.zone_pad_atr * atr_now

        # Trend SMA uyumu (0 ise her zaman açık)
        trend_ok = True
        trend_detail = "Kapalı (tüm yönler)"
        if p.trend_sma_period > 0 and sma_now is not None:
            if direction == Direction.BUY:
                trend_ok = last_bar.close >= sma_now
                trend_detail = f"Kapanış {last_bar.close:.5g} {'>=' if trend_ok else '<'} SMA({p.trend_sma_period}) {sma_now:.5g}"
            else:
                trend_ok = last_bar.close <= sma_now
                trend_detail = f"Kapanış {last_bar.close:.5g} {'<=' if trend_ok else '>'} SMA({p.trend_sma_period}) {sma_now:.5g}"

        # Giriş tetiği kontrolü (retest veya cisd_confirm)
        first_retest_idx: int | None = None
        if p.entry_mode == "cisd_confirm":
            trigger_ok = last_idx == setup.cisd_idx
            trigger_detail = (
                "CISD son kapanmış mumda onaylandı"
                if trigger_ok
                else f"CISD {last_idx - setup.cisd_idx} mum önce gerçekleşti"
            )
        else:
            if last_idx == setup.cisd_idx:
                trigger_ok = False
                trigger_detail = f"OB eşiği ({setup.cisd_level:.5g}) retest bekleniyor"
            else:
                first_retest_idx = next(
                    (
                        m
                        for m in range(setup.cisd_idx + 1, last_idx)
                        if _bar_touched_ob(bars[m], setup, p.zone_pad_atr * float(atrs[m]))
                    ),
                    None,
                )
                prior_touched = first_retest_idx is not None
                if prior_touched:
                    trigger_ok = False
                    trigger_detail = "İlk OB retesti önceki mumda tamamlandı"
                else:
                    if setup.direction == "BEAR":
                        in_zone_live = (setup.cisd_level - pad_now) <= live <= setup.sweep_extreme
                        wick_reject = (
                            last_bar.high >= (setup.cisd_level - pad_now)
                            and last_bar.close <= setup.sweep_extreme
                            and (setup.cisd_level - live) <= (p.max_retest_drift_atr * atr_now)
                        )
                    else:
                        in_zone_live = setup.sweep_extreme <= live <= (setup.cisd_level + pad_now)
                        wick_reject = (
                            last_bar.low <= (setup.cisd_level + pad_now)
                            and last_bar.close >= setup.sweep_extreme
                            and (live - setup.cisd_level) <= (p.max_retest_drift_atr * atr_now)
                        )
                    trigger_ok = in_zone_live or wick_reject
                    if in_zone_live:
                        trigger_detail = f"Fiyat CISD OB bölgesinde ({setup.ob_bottom:.5g}–{setup.ob_top:.5g})"
                    elif wick_reject:
                        trigger_detail = f"OB eşiği ({setup.cisd_level:.5g}) fitille retest edildi ve reddedildi"
                    else:
                        trigger_detail = f"Fiyat ({live:.5g}) OB eşiği ({setup.cisd_level:.5g}) retesti bekliyor"

        sl = (
            setup.sweep_extreme - p.sl_buffer_atr * atr_now
            if setup.direction == "BULL"
            else setup.sweep_extreme + p.sl_buffer_atr * atr_now
        )
        if trigger_ok:
            ref_for_target = live
        elif first_retest_idx is not None:
            ref_for_target = bars[first_retest_idx].close
        else:
            ref_for_target = setup.cisd_level
        valid_sl_side = (sl < live) if direction == Direction.BUY else (sl > live)
        ref_sl_ok = (sl < ref_for_target) if direction == Direction.BUY else (sl > ref_for_target)
        risk_dist = abs(live - sl) if valid_sl_side else 0.0
        plan_risk_dist = abs(ref_for_target - sl) if ref_sl_ok else 0.0
        liq_target = (
            cisd_find_external_target(
                bars, sw_list, setup.direction, ref_for_target, plan_risk_dist, atr_now, last_idx, p
            )
            if plan_risk_dist > 0
            else None
        )
        bos_trail = cisd_find_bos_protected_trail(bars, sw_list, setup, last_idx)
        overlays = _build_cisd_overlays(
            self.id, bars, atrs, sma_vals, p, sw_list, sweeps, setup, liq_target, bos_trail
        )

        checklist: list[dict[str, Any]] = [
            {
                "step": "1. Likidite Süpürmesi (Sweep)",
                "ok": True,
                "detail": f"{'SSL' if setup.direction == 'BULL' else 'BSL'} @ {setup.swept_level:.5g} (fitil {setup.sweep_extreme:.5g})",
            },
            {
                "step": "2. CISD & Order Block Onayı",
                "ok": True,
                "detail": f"CISD @ {setup.cisd_level:.5g} (+{setup.cisd_idx - setup.sweep_idx} mum)",
            },
        ]
        if p.trend_sma_period > 0:
            checklist.append(
                {
                    "step": f"Trend Filtresi (SMA {p.trend_sma_period})",
                    "ok": trend_ok,
                    "detail": trend_detail,
                }
            )
        checklist.append(
            {
                "step": f"3. Giriş Tetiği ({p.entry_mode})",
                "ok": trigger_ok,
                "detail": trigger_detail,
            }
        )

        if not trend_ok:
            bd_trend = {"sweep": CISD_WEIGHTS["sweep"], "cisd_ob": 15}
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=sum(bd_trend.values()),
                stage_code="TREND_FILTER",
                reason=f"Trend SMA({p.trend_sma_period}) ters yönde ({trend_detail})",
                stop_loss=sl if valid_sl_side else None,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=setup.ob_top,
                zone_bottom=setup.ob_bottom,
                score_breakdown=bd_trend,
                checklist=checklist,
                overlays=overlays,
            )

        if not trigger_ok:
            if liq_target is not None:
                checklist.append(
                    {
                        "step": "Beklenen Dış Likidite Hedefi (DOL)",
                        "ok": True,
                        "detail": f"Hedef {liq_target.kind} @ {liq_target.swing_price:.5g} (~{liq_target.rr:.2f}R)",
                    }
                )
            bd_wait = {"sweep": CISD_WEIGHTS["sweep"], "cisd_ob": CISD_WEIGHTS["cisd_ob"]}
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=sum(bd_wait.values()),
                stage_code="WAIT_ZONE",
                reason=f"Sweep + CISD hazır; {trigger_detail}",
                stop_loss=sl if valid_sl_side else None,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=setup.ob_top,
                zone_bottom=setup.ob_bottom,
                score_breakdown=bd_wait,
                checklist=checklist,
                overlays=overlays,
            )

        r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
        r_ok = valid_sl_side and risk_dist > 0 and (p.r_min_atr <= r_atr <= p.r_max_atr)
        checklist.append(
            {
                "step": "4. Yapısal SL & Risk Bandı",
                "ok": r_ok,
                "detail": f"{r_atr:.2f}×ATR (hedef {p.r_min_atr:g}–{p.r_max_atr:g}×ATR)",
            }
        )

        if not r_ok:
            bd_r = {
                "sweep": CISD_WEIGHTS["sweep"],
                "cisd_ob": CISD_WEIGHTS["cisd_ob"],
                "retest": CISD_WEIGHTS["retest"],
            }
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=sum(bd_r.values()),
                stage_code="R_BAND",
                reason=f"Yapısal SL mesafesi ATR bandı dışında ({r_atr:.2f}×ATR)",
                entry_price=live,
                stop_loss=sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=setup.ob_top,
                zone_bottom=setup.ob_bottom,
                score_breakdown=bd_r,
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if direction == Direction.BUY else -1.0
        if liq_target is not None:
            tp1 = liq_target.tp_price
            tp2 = live + sign * risk_dist * max(liq_target.rr * 1.5, ctx.tp_r_multiple * 2.0)
            dol_pts = CISD_WEIGHTS["liquidity_dol"]
            checklist.append(
                {
                    "step": "5. Dış Likidite Hedefi (DOL)",
                    "ok": True,
                    "detail": f"Hedef {liq_target.kind} @ {liq_target.swing_price:.5g} ({liq_target.rr:.2f}R)",
                }
            )
            reason_suffix = f"Hedef {liq_target.kind} {liq_target.tp_price:.5g} ({liq_target.rr:.2f}R)"
        else:
            tp1 = live + sign * risk_dist * ctx.tp_r_multiple
            tp2 = live + sign * risk_dist * max(4.0, ctx.tp_r_multiple * 2.0)
            dol_pts = 5
            checklist.append(
                {
                    "step": "5. Kâr Al Hedefi (R:R)",
                    "ok": True,
                    "detail": f"Sabit {ctx.tp_r_multiple:g}R ({tp1:.5g})",
                }
            )
            reason_suffix = f"TP {ctx.tp_r_multiple:g}R"

        bd_ready = {
            "sweep": CISD_WEIGHTS["sweep"],
            "cisd_ob": CISD_WEIGHTS["cisd_ob"],
            "retest": CISD_WEIGHTS["retest"],
            "r_band": CISD_WEIGHTS["r_band"],
            "liquidity_dol": dol_pts,
        }
        swp_ts = int(setup.sweep_time.timestamp())
        zkey = (
            f"{ctx.symbol}|{self.id}|{direction.value}|{swp_ts}|"
            f"{round(setup.ob_top, 5)}|{round(setup.ob_bottom, 5)}"
        )

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=direction,
            score=sum(bd_ready.values()),
            stage_code="READY",
            reason=f"Sweep + CISD Retest {direction.value} · {reason_suffix}",
            entry_price=live,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=setup.ob_top,
            zone_bottom=setup.ob_bottom,
            score_breakdown=bd_ready,
            checklist=checklist,
            overlays=overlays,
        )

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        if isinstance(decision.overlays, dict) and decision.overlays.get("layers_meta"):
            return dict(decision.overlays)
        p: SweepCisdRetestParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        min_req = max(40, p.trend_sma_period)
        if len(ctx.bars) < min_req:
            out = empty_overlays(self.id)
            meta = [
                make_layer_meta("ob", "CISD OB", default_visible=True, color="rose", count=0),
                make_layer_meta("bos", "CISD & Trail", default_visible=True, color="blue", count=0),
                make_layer_meta("liquidity", "Sweep & Hedef DOL", default_visible=True, color="purple", count=0),
                make_layer_meta("markers", "SWEEP Oku", default_visible=True, color="emerald", count=0),
            ]
            if p.trend_sma_period > 0:
                meta.append(
                    make_layer_meta("indicators", f"SMA({p.trend_sma_period})", default_visible=False, color="sky", count=0)
                )
            meta.append(make_layer_meta("swings", f"Swing k={p.swing_k}", default_visible=False, color="amber", count=0))
            out["layers_meta"] = meta
            return out
        dec = self.evaluate(ctx)
        return dict(dec.overlays) if isinstance(dec.overlays, dict) else empty_overlays(self.id)
