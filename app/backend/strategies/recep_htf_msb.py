"""Recep HTF/ MSB Stratejisi — Modüler Çoklu Zaman Dilimli (1H/15M Sweep -> 5M MSB) Eklenti.

Uygulanan Kurallar (Sıfır Look-Ahead, Tek Kaynak):
1. Dış Yapı Swing (4 Mum Kuralı + İç Yapı Elemesi + Gövde Tetik / Fitil Koordinat):
   - Mevcut ana [active_SL, active_SH] aralığı içindeki tepe/dipler iç yapıdır ve swing sayılmaz.
   - Yeni dış yapı tetik şartı: aktif seviye ötesinde gövde kapanışı + tepe/dip mumu 1. mum sayılarak
     altına/üstüne sarkmadan toplam 4 kapanmış mum (1, 2, 3, 4 -> confirmed_idx = idx + 3).
   - İşaretlenen SH ve o tepeyi yaptıran SL (veya simetriği) daima fitil uçlarından (high/low) alınır.
2. Faz 1 — Üst Zaman Dilimi (1H / 15M) Geçerli Likidite Alımı (Sweep):
   - Varsayılan htf_mode="both"; aynı bölgede 1H ve 15M çakışırsa 1H öncelikli tekilleştirme (dedup).
   - Fitil geçerli dış SH/SL seviyesini aşar, HTF mumu seviye içinde kapanır (kalıcı gövde kırılımı yok).
   - Ötesine mum gelmeme kuralı: sweep mumunun fitil ucunu sonraki herhangi bir mum aşarsa sweep geçersizdir.
3. Faz 2 & 3 — Alt Zaman Dilimi (5M) MSB/MSS & Doğrudan Giriş:
   - Likiditeyi alan son dalganın başlangıcındaki 5M dip/tepe seviyesi referans alınır.
   - 5M mum kapanışı bu seviyeyi kırdığında retest beklenmeden doğrudan giriş sinyali üretilir.
4. Faz 4 — SL, Hibrit TP (~1:2.5) ve Opsiyonel Engel Kalkanı:
   - SL = sweep fitil ucu arkası (± sl_buffer_atr × ATR).
   - TP = [1.8R, 3.5R] bandında karşı dış likidite varsa orası; yoksa sabit 1:2.5 R:R.
   - skip_if_tp_blocked=True ise <1.8R mesafede engelleyici dış likidite varken işlem pas geçilir.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Sequence

from pydantic import BaseModel, Field

from app.backend.common.instruments import normalize_symbol
from app.backend.common.types import Direction, OHLCVBar, StrategyDecision
from app.backend.engine.smc_causal import calculate_atr
from app.backend.strategies.base import (
    BaseStrategy,
    StrategyContext,
    empty_overlays,
    make_layer_meta,
)

HTF_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

RECEP_WEIGHTS = {
    "htf_sweep": 40,
    "msb_confirm": 30,
    "r_tp_valid": 15,
}


class RecepHtfMsbParams(BaseModel):
    htf_mode: Literal["both", "1h", "15m"] = Field(
        default="both",
        title="Faz 1 Üst TF Modu",
        description="both: 1H + 15M (çakışmada 1H öncelikli); veya yalnız 1h / 15m",
    )
    swing_confirm_bars: int = Field(
        default=4,
        ge=3,
        le=8,
        title="Swing Onay Mumu (4 Mum Kuralı)",
        description="Tepe/dip mumu 1. mum sayılarak altına/üstüne sarkmadan geçmesi gereken mum sayısı",
    )
    sweep_lookback_bars: int = Field(
        default=72,
        ge=10,
        le=200,
        title="Sweep Bakış Penceresi (HTF Mum)",
        description="Süpürülecek HTF dış swing'in azami HTF mum yaşı",
    )
    sweep_protect_bars: int = Field(
        default=4,
        ge=1,
        le=24,
        title="Sweep Koruma Penceresi (HTF Mum)",
        description="İnceleme grafiğinde geçmiş bir sweep'in geçerli kalması için ekstremi aşılmadan geçmesi gereken HTF mum sayısı",
    )
    max_sweep_cluster_bars: int = Field(
        default=2,
        ge=1,
        le=4,
        title="Max Sweep Küme Mumu",
        description="Gövde kırılımı olmadan ardışık fitil genişlemesinde son mumu asıl sweep sayma sınırı (1=yalnız tek mum, 2=2 mumlu sweep destekli)",
    )
    msb_window_bars: int = Field(
        default=24,
        ge=4,
        le=72,
        title="5M MSB Penceresi (Mum)",
        description="HTF sweep kapanışından sonra 5M MSB/MSS kırılımı için azami 5M mum sayısı",
    )
    reject_pre_close_msb: bool = Field(
        default=True,
        title="HTF Kapanışı Öncesi Bayat MSB'yi Ele",
        description="True ise HTF sweep mumu kapanmadan önceki 5M mumlarda zaten kırılmış bayat MSB kurulumlarını pas geçer",
    )
    ltf_swing_k: int = Field(
        default=2,
        ge=1,
        le=5,
        title="5M Dalga Swing K",
        description="Likiditeyi alan 5M dalga başlangıcını tespit etmek için sol/sağ mum sayısı",
    )
    dedup_price_atr: float = Field(
        default=0.35,
        ge=0.05,
        le=2.0,
        title="1H/15M Çakışma Eşiği (ATR)",
        description="1H ve 15M sweep seviyeleri bu ATR mesafesi içinde çakışırsa 1H önceliklenir",
    )
    sl_buffer_atr: float = Field(
        default=0.08,
        ge=0.0,
        le=1.5,
        title="SL Tamponu (ATR)",
        description="Sweep fitil ekstremi arkasına eklenen 5M ATR(14) tamponu",
    )
    default_rr: float = Field(
        default=2.5,
        ge=1.2,
        le=6.0,
        title="Varsayılan R:R Hedefi",
        description="[min_target_rr, max_target_rr] bandında karşı likidite yoksa kullanılacak R:R",
    )
    min_target_rr: float = Field(
        default=1.8,
        ge=1.0,
        le=4.0,
        title="Min Karşı Likidite (R)",
        description="Yapısal karşı likidite hedefi için alt R:R sınırı",
    )
    max_target_rr: float = Field(
        default=3.5,
        ge=1.5,
        le=8.0,
        title="Max Karşı Likidite (R)",
        description="Yapısal karşı likidite hedefi için üst R:R sınırı",
    )
    skip_if_tp_blocked: bool = Field(
        default=False,
        title="Engelleyici Likiditede Pas Geç",
        description="True ise karşı yönde min_target_rr (1.8R) altında dış likidite varken işleme girmez",
    )
    r_min_atr: float = Field(
        default=0.4,
        ge=0.1,
        le=5.0,
        title="Min Risk (5M ATR)",
        description="İzin verilen minimum yapısal stop mesafesi",
    )
    r_max_atr: float = Field(
        default=6.0,
        ge=1.0,
        le=20.0,
        title="Max Risk (5M ATR)",
        description="İzin verilen maksimum yapısal stop mesafesi",
    )


@dataclass(frozen=True)
class ExtSwing:
    kind: Literal["H", "L"]
    idx: int
    confirmed_idx: int
    price: float
    timestamp: datetime


@dataclass
class HtfSweep:
    htf: str
    direction: Literal["BULL", "BEAR"]
    sweep_idx: int
    sw_idx: int
    swept_level: float
    swept_swing_time: datetime
    sweep_extreme: float
    bar_open_ts: int
    bar_close_ts: int
    bar_time: datetime
    invalidated_at_idx: int | None = None
    cluster_len: int = 1


@dataclass(frozen=True)
class LtfSwing:
    kind: Literal["H", "L"]
    idx: int
    confirmed_idx: int
    price: float
    timestamp: datetime


@dataclass(frozen=True)
class RecepSetup:
    sweep: HtfSweep
    ext_5m_idx: int
    msb_swing: LtfSwing
    msb_level: float
    msb_idx: int
    msb_time: datetime
    sl: float
    tp_price: float
    tp_kind: str
    tp_rr: float
    tp_target_time: datetime | None
    atr_5m: float
    blocked_by_near_liq: bool = False


def _is_local_high_4bar(bars: Sequence[OHLCVBar], cand_idx: int, confirm_bars: int) -> bool:
    if cand_idx < 0 or cand_idx + confirm_bars - 1 >= len(bars):
        return False
    hi = bars[cand_idx].high
    if cand_idx > 0 and bars[cand_idx - 1].high > hi:
        return False
    return all(bars[cand_idx + j].high <= hi for j in range(1, confirm_bars))


def _is_local_low_4bar(bars: Sequence[OHLCVBar], cand_idx: int, confirm_bars: int) -> bool:
    if cand_idx < 0 or cand_idx + confirm_bars - 1 >= len(bars):
        return False
    lo = bars[cand_idx].low
    if cand_idx > 0 and bars[cand_idx - 1].low < lo:
        return False
    return all(bars[cand_idx + j].low >= lo for j in range(1, confirm_bars))


def _contiguous_high_peak(
    bars: Sequence[OHLCVBar],
    breakout_idx: int,
    min_idx: int,
    level: float,
) -> int:
    best_idx = breakout_idx
    best_hi = bars[breakout_idx].high
    k = breakout_idx - 1
    while k >= min_idx and bars[k].high > level:
        if bars[k].high > best_hi:
            best_hi = bars[k].high
            best_idx = k
        k -= 1
    return best_idx


def _contiguous_low_trough(
    bars: Sequence[OHLCVBar],
    breakout_idx: int,
    min_idx: int,
    level: float,
) -> int:
    best_idx = breakout_idx
    best_lo = bars[breakout_idx].low
    k = breakout_idx - 1
    while k >= min_idx and bars[k].low < level:
        if bars[k].low < best_lo:
            best_lo = bars[k].low
            best_idx = k
        k -= 1
    return best_idx


def detect_external_swings_4bar(
    bars: Sequence[OHLCVBar],
    confirm_bars: int = 4,
) -> list[ExtSwing]:
    """
    Nedensel (sıfır look-ahead) Dış Yapı Swing tespiti:
    - 4 mum kuralı: Tepe/dip mumu 1. mum sayılarak toplam `confirm_bars` (4) mumda aşılmamalı.
    - İç yapı geçersizdir: Mevcut [active_sl, active_sh] dışına gövde kapanışı olmadan içeride
      oluşan hiçbir tepe/dip swing sayılmaz.
    - Yeni tepe/dip oluştuğunda koordinatlar fitil uçlarından (high/low) alınır ve karşıt
      neden olan son dip/tepe de çift halinde tescil edilir.
    """
    n = len(bars)
    if n < confirm_bars * 2:
        return []

    # 1. Başlangıç dış yapısını (ilk onaylı ve boot_idx'e kadar kırılmamış 4-mum tepe & dip çifti) nedensel kur
    first_h: ExtSwing | None = None
    first_l: ExtSwing | None = None
    boot_idx = 0
    for i in range(confirm_bars - 1, n):
        # Henüz eşleşme tamamlanmadan ihlal edilen başlangıç adaylarını temizle
        if first_h is not None and bars[i].high > first_h.price:
            first_h = None
        if first_l is not None and bars[i].low < first_l.price:
            first_l = None
        p_idx = i - (confirm_bars - 1)
        if first_h is None and _is_local_high_4bar(bars, p_idx, confirm_bars):
            first_h = ExtSwing("H", p_idx, i, float(bars[p_idx].high), bars[p_idx].timestamp)
        if first_l is None and _is_local_low_4bar(bars, p_idx, confirm_bars):
            first_l = ExtSwing("L", p_idx, i, float(bars[p_idx].low), bars[p_idx].timestamp)
        if first_h is not None and first_l is not None and first_h.price > first_l.price:
            boot_idx = i
            break

    if first_h is None or first_l is None or first_h.price <= first_l.price:
        return []

    out: list[ExtSwing] = sorted([first_h, first_l], key=lambda s: (s.idx, s.kind))
    active_sh = first_h
    active_sl = first_l

    up_break = False
    cand_sh_idx: int | None = None
    down_break = False
    cand_sl_idx: int | None = None

    # 2. Ana dış yapı durum makinesi
    for i in range(boot_idx + 1, n):
        b = bars[i]

        # Yükseliş kırılımı (gövde kapanışı > active_sh.price)
        if not up_break:
            if b.close > active_sh.price:
                up_break = True
                cand_sh_idx = _contiguous_high_peak(bars, i, active_sh.idx + 1, active_sh.price)
        else:
            assert cand_sh_idx is not None
            if b.high > bars[cand_sh_idx].high:
                cand_sh_idx = i
            elif (i - cand_sh_idx + 1) >= confirm_bars:
                new_sh = ExtSwing(
                    "H",
                    cand_sh_idx,
                    i,
                    float(bars[cand_sh_idx].high),
                    bars[cand_sh_idx].timestamp,
                )
                seg_start = max(active_sh.idx + 1, active_sl.idx)
                if seg_start < cand_sh_idx:
                    sl_idx = min(range(seg_start, cand_sh_idx), key=lambda k: bars[k].low)
                    sl_low = bars[sl_idx].low
                    if (
                        sl_idx > active_sl.idx
                        and (i - sl_idx + 1) >= confirm_bars
                        and all(bars[k].low >= sl_low for k in range(sl_idx + 1, i + 1))
                    ):
                        new_sl = ExtSwing(
                            "L",
                            sl_idx,
                            i,
                            float(sl_low),
                            bars[sl_idx].timestamp,
                        )
                        out.append(new_sl)
                        active_sl = new_sl
                out.append(new_sh)
                active_sh = new_sh
                up_break = False
                cand_sh_idx = None
                if down_break and cand_sl_idx is not None and bars[cand_sl_idx].low >= active_sl.price:
                    down_break = False
                    cand_sl_idx = None

        # Düşüş kırılımı (gövde kapanışı < active_sl.price)
        if not down_break:
            if b.close < active_sl.price:
                down_break = True
                cand_sl_idx = _contiguous_low_trough(bars, i, active_sl.idx + 1, active_sl.price)
        else:
            assert cand_sl_idx is not None
            if b.low < bars[cand_sl_idx].low:
                cand_sl_idx = i
            elif (i - cand_sl_idx + 1) >= confirm_bars:
                new_sl = ExtSwing(
                    "L",
                    cand_sl_idx,
                    i,
                    float(bars[cand_sl_idx].low),
                    bars[cand_sl_idx].timestamp,
                )
                seg_start = max(active_sl.idx + 1, active_sh.idx)
                if seg_start < cand_sl_idx:
                    sh_idx = max(range(seg_start, cand_sl_idx), key=lambda k: bars[k].high)
                    sh_high = bars[sh_idx].high
                    if (
                        sh_idx > active_sh.idx
                        and (i - sh_idx + 1) >= confirm_bars
                        and all(bars[k].high <= sh_high for k in range(sh_idx + 1, i + 1))
                    ):
                        new_sh = ExtSwing(
                            "H",
                            sh_idx,
                            i,
                            float(sh_high),
                            bars[sh_idx].timestamp,
                        )
                        out.append(new_sh)
                        active_sh = new_sh
                out.append(new_sl)
                active_sl = new_sl
                down_break = False
                cand_sl_idx = None
                if up_break and cand_sh_idx is not None and bars[cand_sh_idx].high <= active_sh.price:
                    up_break = False
                    cand_sh_idx = None

    return out


def _is_sweep_held_for_display(swp: HtfSweep, protect_bars: int) -> bool:
    """
    İnceleme grafiğinde (1H/15M) geçmiş geçerli sweep'lerin görünürlük şartı:
    Ekstremi hiç aşılmadıysa veya en az `protect_bars` HTF mumu boyunca korunduktan sonra
    günler/saatler sonra aşıldıysa geçerli (başarılı) sweep olarak gösterilir.
    """
    if swp.invalidated_at_idx is None:
        return True
    return (swp.invalidated_at_idx - swp.sweep_idx) >= max(1, protect_bars)


def detect_valid_htf_sweeps(
    bars: Sequence[OHLCVBar],
    ext_swings: Sequence[ExtSwing],
    htf: str,
    max_lookback: int = 72,
    max_cluster_bars: int = 2,
) -> list[HtfSweep]:
    """
    Yalnızca onaylı ve kırılmamış dış yapı SH/SL üzerinde oluşan HTF likidite alımlarını (Sweep)
    tespit eder ve sonraki mumlarda fitil ucunun aşılması durumunda `invalidated_at_idx`
    kaydını işaretler. Ardışık 2+ mumlu sweep kümesinde gövde kırılımı olmadan fitil genişlerse
    önceki mum geçersizleştirilir ve son reddeden mum yeni sweep olarak tescillenir.
    """
    htf_sec = HTF_SECONDS.get(htf.lower(), 3600)
    by_conf: dict[int, list[ExtSwing]] = {}
    for sw in ext_swings:
        by_conf.setdefault(sw.confirmed_idx, []).append(sw)

    intact_h: list[ExtSwing] = []
    intact_l: list[ExtSwing] = []
    sweeps: list[HtfSweep] = []

    for i, b in enumerate(bars):
        # 1. Önceki mumda onaylanan ve onay anına kadar ihlal edilmemiş dış swing'leri havuza ekle (sıfır look-ahead)
        for sw in by_conf.get(i - 1, []):
            if sw.kind == "H":
                if all(bars[k].high <= sw.price for k in range(sw.idx + 1, i)):
                    intact_h.append(sw)
            else:
                if all(bars[k].low >= sw.price for k in range(sw.idx + 1, i)):
                    intact_l.append(sw)

        open_ts = int(b.timestamp.timestamp())
        close_ts = open_ts + htf_sec

        # 2. Mevcut aktif sweep'ler için "ötesine mum gelmeme" kontrolü (+ ardışık küme devamı)
        bear_cluster_cands: list[HtfSweep] = []
        bull_cluster_cands: list[HtfSweep] = []
        for swp in sweeps:
            if swp.invalidated_at_idx is not None:
                continue
            if swp.direction == "BEAR" and b.high > swp.sweep_extreme:
                swp.invalidated_at_idx = i
                if (
                    i == swp.sweep_idx + 1
                    and swp.cluster_len < max_cluster_bars
                    and b.close < swp.swept_level
                ):
                    bear_cluster_cands.append(
                        HtfSweep(
                            htf=htf.lower(),
                            direction="BEAR",
                            sweep_idx=i,
                            sw_idx=swp.sw_idx,
                            swept_level=swp.swept_level,
                            swept_swing_time=swp.swept_swing_time,
                            sweep_extreme=float(b.high),
                            bar_open_ts=open_ts,
                            bar_close_ts=close_ts,
                            bar_time=b.timestamp,
                            cluster_len=swp.cluster_len + 1,
                        )
                    )
            elif swp.direction == "BULL" and b.low < swp.sweep_extreme:
                swp.invalidated_at_idx = i
                if (
                    i == swp.sweep_idx + 1
                    and swp.cluster_len < max_cluster_bars
                    and b.close > swp.swept_level
                ):
                    bull_cluster_cands.append(
                        HtfSweep(
                            htf=htf.lower(),
                            direction="BULL",
                            sweep_idx=i,
                            sw_idx=swp.sw_idx,
                            swept_level=swp.swept_level,
                            swept_swing_time=swp.swept_swing_time,
                            sweep_extreme=float(b.low),
                            bar_open_ts=open_ts,
                            bar_close_ts=close_ts,
                            bar_time=b.timestamp,
                            cluster_len=swp.cluster_len + 1,
                        )
                    )

        # 3. BSL (Üst tepe) Sweep kontrolü — Short
        keep_h: list[ExtSwing] = []
        swept_h_cands: list[ExtSwing] = []
        for sh in intact_h:
            if (i - sh.idx) > max_lookback:
                continue
            if b.close >= sh.price:
                continue  # Gövde kırılımı: sweep değil
            if b.high > sh.price and b.close < sh.price:
                swept_h_cands.append(sh)
                continue
            keep_h.append(sh)
        intact_h = keep_h
        if swept_h_cands:
            best_sh = max(swept_h_cands, key=lambda s: (s.price, s.idx))
            bear_cluster_cands.append(
                HtfSweep(
                    htf=htf.lower(),
                    direction="BEAR",
                    sweep_idx=i,
                    sw_idx=best_sh.idx,
                    swept_level=best_sh.price,
                    swept_swing_time=best_sh.timestamp,
                    sweep_extreme=float(b.high),
                    bar_open_ts=open_ts,
                    bar_close_ts=close_ts,
                    bar_time=b.timestamp,
                )
            )
        if bear_cluster_cands:
            sweeps.append(max(bear_cluster_cands, key=lambda s: (s.swept_level, s.sw_idx)))

        # 4. SSL (Alt dip) Sweep kontrolü — Long
        keep_l: list[ExtSwing] = []
        swept_l_cands: list[ExtSwing] = []
        for sl in intact_l:
            if (i - sl.idx) > max_lookback:
                continue
            if b.close <= sl.price:
                continue  # Gövde kırılımı: sweep değil
            if b.low < sl.price and b.close > sl.price:
                swept_l_cands.append(sl)
                continue
            keep_l.append(sl)
        intact_l = keep_l
        if swept_l_cands:
            best_sl = min(swept_l_cands, key=lambda s: (s.price, -s.idx))
            bull_cluster_cands.append(
                HtfSweep(
                    htf=htf.lower(),
                    direction="BULL",
                    sweep_idx=i,
                    sw_idx=best_sl.idx,
                    swept_level=best_sl.price,
                    swept_swing_time=best_sl.timestamp,
                    sweep_extreme=float(b.low),
                    bar_open_ts=open_ts,
                    bar_close_ts=close_ts,
                    bar_time=b.timestamp,
                )
            )
        if bull_cluster_cands:
            sweeps.append(min(bull_cluster_cands, key=lambda s: (s.swept_level, -s.sw_idx)))

    return sweeps


def detect_ltf_swings(bars: Sequence[OHLCVBar], k: int = 2) -> list[LtfSwing]:
    """5M dalga başlangıç dip/tepeleri için nedensel fraktal swing tespiti."""
    n = len(bars)
    if n < 2 * k + 1:
        return []
    out: list[LtfSwing] = []
    for i in range(k, n - k):
        hi, lo = bars[i].high, bars[i].low
        is_h = all(hi > bars[i - j].high and hi >= bars[i + j].high for j in range(1, k + 1))
        is_l = all(lo < bars[i - j].low and lo <= bars[i + j].low for j in range(1, k + 1))
        if is_h:
            out.append(LtfSwing("H", i, i + k, float(hi), bars[i].timestamp))
        if is_l:
            out.append(LtfSwing("L", i, i + k, float(lo), bars[i].timestamp))
    return out


def _dedup_htf_sweeps(
    sweeps_1h: Sequence[HtfSweep],
    sweeps_15m: Sequence[HtfSweep],
    atrs_15m: Sequence[float],
    fallback_atr: float,
    dedup_price_atr: float,
) -> list[HtfSweep]:
    """
    Aynı fiyat bölgesinde (ve yakın zaman aralığında) 1H ve 15M sweep'i çakışırsa
    1H öncelikli nedensel (sıfır look-ahead) tekilleştirme yapar:
    Bir 1H sweep yalnızca 15M sweep kapandığı anda zaten kapalıysa (`sw1h.bar_close_ts <= sw15.bar_close_ts`)
    15M sweep'ini bastırır.
    """
    merged: list[HtfSweep] = list(sweeps_1h)
    for sw15 in sweeps_15m:
        atr_here = (
            float(atrs_15m[sw15.sweep_idx])
            if 0 <= sw15.sweep_idx < len(atrs_15m) and atrs_15m[sw15.sweep_idx] > 0
            else fallback_atr
        )
        tol = max(0.0, dedup_price_atr * atr_here)
        overlaps = any(
            sw1h.direction == sw15.direction
            and sw1h.bar_close_ts <= sw15.bar_close_ts
            and (sw15.bar_close_ts - sw1h.bar_close_ts) <= 7200
            and abs(sw1h.swept_level - sw15.swept_level) <= max(tol, sw1h.swept_level * 0.0015)
            for sw1h in sweeps_1h
        )
        if not overlaps:
            merged.append(sw15)
    merged.sort(key=lambda s: (s.bar_close_ts, 0 if s.htf == "1h" else 1))
    return merged


def _find_sweep_ext_5m_idx(
    bars_5m: Sequence[OHLCVBar],
    swp: HtfSweep,
    post_start_idx: int,
) -> int:
    """Sweep HTF mumuna karşılık gelen 5M itki ekstrem mumunun indeksini bulur."""
    hi_lim = min(len(bars_5m), post_start_idx + 1)
    # 1. Önce yalnızca sweep HTF mumunun kendi aralığı [bar_open_ts, bar_close_ts)
    cand_indices = [
        idx
        for idx in range(0, hi_lim)
        if swp.bar_open_ts <= int(bars_5m[idx].timestamp.timestamp()) < swp.bar_close_ts
    ]
    # 2. Veri boşluğu / hizalama kayması varsa bir önceki HTF mumu yedeği
    if not cand_indices:
        win_start_ts = swp.bar_open_ts - HTF_SECONDS.get(swp.htf, 3600)
        cand_indices = [
            idx
            for idx in range(0, hi_lim)
            if win_start_ts <= int(bars_5m[idx].timestamp.timestamp()) < swp.bar_close_ts
        ]
    if not cand_indices:
        cand_indices = [max(0, post_start_idx - 1)]

    if swp.direction == "BEAR":
        return max(cand_indices, key=lambda idx: bars_5m[idx].high)
    return min(cand_indices, key=lambda idx: bars_5m[idx].low)


def _collect_impulse_base_candidates(
    bars_5m: Sequence[OHLCVBar],
    swings_5m: Sequence[LtfSwing],
    swp: HtfSweep,
    ext_idx: int,
    swing_indices: Sequence[int] | None = None,
) -> list[LtfSwing]:
    """
    `ext_idx` öncesindeki son 48 5M mum içinde, itki sırasında kırılmamış
    aday 5M dalga başlangıç dip/tepelerini en yeniden en eskiye döndürür.
    """
    want_kind: Literal["H", "L"] = "L" if swp.direction == "BEAR" else "H"
    lo_bound = max(0, ext_idx - 48)

    if swing_indices is not None:
        end_pos = bisect.bisect_left(swing_indices, ext_idx)
        start_pos = bisect.bisect_left(swing_indices, lo_bound)
        window = swings_5m[start_pos:end_pos]
    else:
        window = swings_5m

    cands: list[LtfSwing] = []
    for sw in reversed(window):
        if sw.kind != want_kind:
            continue
        if sw.idx >= ext_idx:
            continue
        if sw.idx < lo_bound:
            break
        if swp.direction == "BEAR":
            if sw.price >= swp.sweep_extreme:
                continue
            if any(bars_5m[m].close < sw.price for m in range(sw.idx + 1, ext_idx + 1)):
                continue
        else:
            if sw.price <= swp.sweep_extreme:
                continue
            if any(bars_5m[m].close > sw.price for m in range(sw.idx + 1, ext_idx + 1)):
                continue
        cands.append(sw)
    return cands


def _is_msb_broken_before_htf_close(
    bars_5m: Sequence[OHLCVBar],
    swp: HtfSweep,
    msb_swing: LtfSwing,
    ext_idx: int,
    start_5m_idx: int,
) -> bool:
    """5M MSB seviyesi HTF mumu kapanmadan (start_5m_idx öncesi) çoktan kırıldıysa True döner."""
    if start_5m_idx <= ext_idx + 1:
        return False
    if swp.direction == "BEAR":
        return any(bars_5m[m].close < msb_swing.price for m in range(ext_idx + 1, start_5m_idx))
    return any(bars_5m[m].close > msb_swing.price for m in range(ext_idx + 1, start_5m_idx))


def _find_impulse_base_swing(
    bars_5m: Sequence[OHLCVBar],
    swings_5m: Sequence[LtfSwing],
    swp: HtfSweep,
    post_start_idx: int,
    max_causal_idx: int,
    *,
    reject_pre_close_msb: bool = True,
    swing_indices: Sequence[int] | None = None,
) -> tuple[int, LtfSwing] | None:
    """
    Likiditeyi alan 5M itki dalgasının ekstrem mumunu (`ext_5m_idx`) ve bu dalganın
    başlangıcındaki kırılmamış 5M swing dip/tepesini (`msb_swing`) bulur.
    """
    if post_start_idx <= 0 or not bars_5m:
        return None
    ext_idx = _find_sweep_ext_5m_idx(bars_5m, swp, post_start_idx)
    cands = _collect_impulse_base_candidates(bars_5m, swings_5m, swp, ext_idx, swing_indices=swing_indices)
    for sw in cands:
        if sw.confirmed_idx > max_causal_idx:
            continue
        if reject_pre_close_msb and _is_msb_broken_before_htf_close(
            bars_5m, swp, sw, ext_idx, post_start_idx
        ):
            return None
        return ext_idx, sw
    return None


def _resolve_hybrid_tp(
    *,
    direction: Literal["BULL", "BEAR"],
    entry_px: float,
    risk_dist: float,
    ext_pools: Sequence[tuple[Sequence[OHLCVBar], Sequence[ExtSwing], int]],
    at_close_ts: int,
    p: RecepHtfMsbParams,
) -> tuple[float, str, float, datetime | None, bool]:
    """
    Faz 4 Hibrit TP:
    - [min_target_rr, max_target_rr] (1.8R–3.5R) bandında karşı yönde kırılmamış dış yapı
      likiditesi varsa en yakınını seçer.
    - Yoksa sabit `default_rr` (1:2.5) hedefine yerleşir.
    - `blocked_by_near_liq`: < min_target_rr mesafede engelleyici dış likidite varsa True döner.
    """
    sign = 1.0 if direction == "BULL" else -1.0
    fallback_tp = entry_px + sign * risk_dist * p.default_rr

    if risk_dist <= 0 or entry_px <= 0:
        return fallback_tp, "RR_2.5", p.default_rr, None, False

    in_band: list[tuple[float, float, str, datetime]] = []
    has_blocking_near = False

    for htf_bars, htf_swings, htf_sec in ext_pools:
        if not htf_bars or not htf_swings:
            continue
        htf_close_ts = [int(b.timestamp.timestamp()) + htf_sec for b in htf_bars]
        end_htf_idx = bisect.bisect_right(htf_close_ts, at_close_ts) - 1
        if end_htf_idx < 0:
            continue

        for sw in htf_swings:
            if sw.confirmed_idx > end_htf_idx:
                continue
            if direction == "BULL" and sw.kind == "H" and sw.price > entry_px:
                if any(htf_bars[m].high > sw.price for m in range(sw.idx + 1, end_htf_idx + 1)):
                    continue
                rr = (sw.price - entry_px) / risk_dist
                if 0.0 < rr < p.min_target_rr:
                    has_blocking_near = True
                elif p.min_target_rr <= rr <= p.max_target_rr:
                    in_band.append((rr, float(sw.price), "BSL", sw.timestamp))
            elif direction == "BEAR" and sw.kind == "L" and sw.price < entry_px:
                if any(htf_bars[m].low < sw.price for m in range(sw.idx + 1, end_htf_idx + 1)):
                    continue
                rr = (entry_px - sw.price) / risk_dist
                if 0.0 < rr < p.min_target_rr:
                    has_blocking_near = True
                elif p.min_target_rr <= rr <= p.max_target_rr:
                    in_band.append((rr, float(sw.price), "SSL", sw.timestamp))

    if in_band:
        best_rr, best_px, best_kind, best_ts = min(in_band, key=lambda item: item[0])
        return best_px, best_kind, round(best_rr, 2), best_ts, has_blocking_near

    return fallback_tp, f"RR_{p.default_rr:g}", p.default_rr, None, has_blocking_near


def _prepare_htf_pools(
    htf_bars: dict[str, list[OHLCVBar]],
    p: RecepHtfMsbParams,
) -> tuple[
    list[HtfSweep],
    list[tuple[Sequence[OHLCVBar], Sequence[ExtSwing], int]],
    dict[str, tuple[list[OHLCVBar], list[ExtSwing], list[HtfSweep]]],
]:
    wanted_tfs = ["1h", "15m"] if p.htf_mode == "both" else [p.htf_mode]
    by_tf: dict[str, tuple[list[OHLCVBar], list[ExtSwing], list[HtfSweep]]] = {}
    ext_pools: list[tuple[Sequence[OHLCVBar], Sequence[ExtSwing], int]] = []

    for tf in wanted_tfs:
        seq = htf_bars.get(tf) or []
        if len(seq) < p.swing_confirm_bars * 2 + 2:
            continue
        swings = detect_external_swings_4bar(seq, confirm_bars=p.swing_confirm_bars)
        sweeps = detect_valid_htf_sweeps(
            seq,
            swings,
            tf,
            max_lookback=p.sweep_lookback_bars,
            max_cluster_bars=p.max_sweep_cluster_bars,
        )
        by_tf[tf] = (seq, swings, sweeps)
        ext_pools.append((seq, swings, HTF_SECONDS[tf]))

    if p.htf_mode == "both":
        sw_1h = by_tf["1h"][2] if "1h" in by_tf else []
        sw_15m = by_tf["15m"][2] if "15m" in by_tf else []
        atrs_15m = calculate_atr(by_tf["15m"][0], 14) if "15m" in by_tf and by_tf["15m"][0] else []
        fallback_atr = 0.0
        if not atrs_15m and "1h" in by_tf and by_tf["1h"][0]:
            atrs_1h = calculate_atr(by_tf["1h"][0], 14)
            fallback_atr = float(atrs_1h[-1]) * 0.5 if atrs_1h else 0.0
        merged_sweeps = _dedup_htf_sweeps(sw_1h, sw_15m, atrs_15m, fallback_atr, p.dedup_price_atr)
    else:
        merged_sweeps = list(by_tf[wanted_tfs[0]][2]) if wanted_tfs[0] in by_tf else []

    return merged_sweeps, ext_pools, by_tf


def _find_msb_trigger_for_sweep(
    bars_5m: Sequence[OHLCVBar],
    swings_5m: Sequence[LtfSwing],
    swp: HtfSweep,
    close_5m_ts: Sequence[int],
    p: RecepHtfMsbParams,
    max_bar_idx: int,
    swing_indices: Sequence[int] | None = None,
) -> tuple[int, LtfSwing, int] | None:
    """
    Tek bir HTF sweep için 5M MSB/MSS tetik mumunu (veya bekleyen aktif referansı)
    her bar `j` anında yalnızca `confirmed_idx <= j` bilgisiyle (canlı–backtest %100 eşit) arar.
    Döndürür: `(ext_5m_idx, msb_swing, msb_idx)` — `msb_idx == -1` ise henüz kırılmamış ve
    sweep ekstremi hâlâ korunuyor (WAIT_ZONE).
    """
    n5 = min(len(bars_5m), max_bar_idx + 1)
    if n5 < 10:
        return None

    # Sweep HTF mumu kapandığında görünür olan ilk 5M bar (ts + 300 >= swp.bar_close_ts)
    start_5m_idx = bisect.bisect_left(close_5m_ts, swp.bar_close_ts, 0, n5)
    if start_5m_idx <= 0 or start_5m_idx >= n5:
        return None

    ext_5m_idx = _find_sweep_ext_5m_idx(bars_5m, swp, start_5m_idx)
    cands = _collect_impulse_base_candidates(
        bars_5m,
        swings_5m,
        swp,
        ext_5m_idx,
        swing_indices=swing_indices,
    )
    if not cands:
        return None

    end_5m_idx = min(n5 - 1, start_5m_idx + p.msb_window_bars)
    last_msb_swing: LtfSwing | None = None
    for j in range(start_5m_idx, end_5m_idx + 1):
        bj = bars_5m[j]
        # Ötesine mum gelmeme kuralı (5M seviyesinde anlık geçersizleşme)
        if swp.direction == "BEAR" and bj.high > swp.sweep_extreme:
            return None
        if swp.direction == "BULL" and bj.low < swp.sweep_extreme:
            return None

        # Bar `j` anında onaylanmış en güncel 5M dalga başlangıç swing'ini seç (sıfır look-ahead)
        msb_swing = next((sw for sw in cands if sw.confirmed_idx <= j), None)
        if msb_swing is None:
            continue

        if p.reject_pre_close_msb and _is_msb_broken_before_htf_close(
            bars_5m, swp, msb_swing, ext_5m_idx, start_5m_idx
        ):
            return None

        last_msb_swing = msb_swing
        if swp.direction == "BEAR" and bj.close < msb_swing.price:
            return (ext_5m_idx, msb_swing, j)
        if swp.direction == "BULL" and bj.close > msb_swing.price:
            return (ext_5m_idx, msb_swing, j)

    # Pencere süresi dolmadıysa ve en az bir onaylı referans swing varsa beklemede
    if last_msb_swing is not None and (n5 - 1 - start_5m_idx) <= p.msb_window_bars:
        return (ext_5m_idx, last_msb_swing, -1)
    return None


class RecepHtfMsbStrategy(BaseStrategy):
    id = "recep_htf_msb"
    name = "Recep HTF/ MSB Stratejisi"
    description = (
        "1H/15M dış yapı likidite alımı (4 mum kuralı + iç yapı elemesi + sweep ötesi ihlal koruması) "
        "sonrası 5M dalga başlangıç dip/tepe kırılımında (MSB/MSS) retest beklemeden doğrudan giriş ve "
        "hibrit ~1:2.5 R:R / karşı likidite hedefli modüler MTF strateji."
    )
    category = "SMC MTF"
    recommended_timeframe = "5m"
    recommended_timeframes = ["5m", "15m", "1h"]
    required_indicators = ["swings", "liquidity_sweep", "bos_choch", "atr_14"]
    params_model = RecepHtfMsbParams

    def required_htf_timeframes(
        self,
        params: dict[str, Any] | None = None,
        ltf_timeframe: str | None = None,
    ) -> list[str]:
        if ltf_timeframe is not None and str(ltf_timeframe).lower() != "5m":
            return []
        p: RecepHtfMsbParams = self.parse_params(params)  # type: ignore[assignment]
        return ["1h", "15m"] if p.htf_mode == "both" else [p.htf_mode]

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        """
        Recep stratejisi hiçbir zaman diliminde veya veri eksikliğinde genel SMC
        (iç yapılı fraktal) fallback'ine düşmez; yalnızca kendi onaylı dış yapı
        swing + geçerli sweep / 5M MSB katmanlarını döndürür.
        """
        if isinstance(decision.overlays, dict) and decision.overlays.get("layers_meta") is not None:
            return dict(decision.overlays)
        p: RecepHtfMsbParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        out = empty_overlays(self.id)
        out["layers_meta"] = [
            make_layer_meta("liquidity", "HTF Sweep", default_visible=True, color="amber", count=0),
            make_layer_meta("markers", "SWP Oku", default_visible=True, color="emerald", count=0),
            make_layer_meta("swings", f"Dış Swing ({p.swing_confirm_bars}m)", default_visible=True, color="rose", count=0),
        ]
        return out

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: RecepHtfMsbParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)
        tf_l = ctx.timeframe.lower()

        if n < 40:
            empty_ov = empty_overlays(self.id)
            empty_ov["layers_meta"] = [
                make_layer_meta("liquidity", "HTF Sweep", default_visible=True, color="amber", count=0),
                make_layer_meta("markers", "SWP Oku", default_visible=True, color="emerald", count=0),
                make_layer_meta("swings", f"Dış Swing ({p.swing_confirm_bars}m)", default_visible=True, color="rose", count=0),
            ]
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=0,
                stage_code="NO_DATA",
                reason=f"En az 40 kapanmış mum gerekli (mevcut {n})",
                checklist=[{"step": "Veri Yeterliliği", "ok": False, "detail": f"{n}/40 mum"}],
                overlays=empty_ov,
            )

        atr_list = calculate_atr(bars, period=14)
        atr_now = float(atr_list[-1]) if atr_list else 0.0
        last_bar = bars[-1]
        live = ctx.live_price if ctx.live_price > 0 else last_bar.close

        # 5M dışındaki tüm zaman dilimlerinde (1m, 15m, 30m, 1h, 4h, 1d) gerçek Recep göstergelerini
        # (4-mum dış swing + geçerli sweep) inceleme görünümü olarak çiz; giriş sinyali yalnızca 5M'de üretilir.
        if tf_l != "5m":
            ext_sw = detect_external_swings_4bar(bars, confirm_bars=p.swing_confirm_bars)
            raw_swp = detect_valid_htf_sweeps(
                bars,
                ext_sw,
                tf_l,
                max_lookback=p.sweep_lookback_bars,
                max_cluster_bars=p.max_sweep_cluster_bars,
            )
            valid_swp = [s for s in raw_swp if _is_sweep_held_for_display(s, p.sweep_protect_bars)]
            active_swp = [s for s in raw_swp if s.invalidated_at_idx is None]
            overlays = self._compose_htf_inspection_overlays(bars, ext_sw, valid_swp, p)
            is_phase1_htf = tf_l in ("15m", "1h")
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=15 if (is_phase1_htf and active_swp) else 0,
                stage_code="WAIT_ZONE" if (is_phase1_htf and active_swp) else "NO_ZONE",
                reason=(
                    f"{tf_l.upper()} inceleme görünümü: {len(ext_sw)} dış swing, {len(valid_swp)} geçerli sweep "
                    f"({len(active_swp)} aktif · girişler 1H/15M Sweep → 5M MSB ile tetiklenir)"
                ),
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[
                    {"step": "Dış Yapı Swing (4 Mum)", "ok": len(ext_sw) >= 2, "detail": f"{len(ext_sw)} dış SH/SL"},
                    {
                        "step": f"Geçerli {tf_l.upper()} Sweep",
                        "ok": len(valid_swp) > 0,
                        "detail": f"{len(valid_swp)} geçerli ({len(active_swp)} aktif)",
                    },
                    {"step": "5M Yürütme TF", "ok": False, "detail": "Canlı giriş için 5m zaman dilimi kullanılır"},
                ],
                overlays=overlays,
            )

        if not ctx.htf_bars:
            ext_sw_5m = detect_external_swings_4bar(bars, confirm_bars=p.swing_confirm_bars)
            raw_swp_5m = detect_valid_htf_sweeps(
                bars,
                ext_sw_5m,
                "5m",
                max_lookback=p.sweep_lookback_bars,
                max_cluster_bars=p.max_sweep_cluster_bars,
            )
            valid_swp_5m = [s for s in raw_swp_5m if _is_sweep_held_for_display(s, p.sweep_protect_bars)]
            overlays = self._compose_htf_inspection_overlays(bars, ext_sw_5m, valid_swp_5m, p)
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=0,
                stage_code="NO_DATA",
                reason="Faz 1 üst zaman dilimi (1H / 15M) mumları bekleniyor",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[{"step": "1H/15M HTF Verisi", "ok": False, "detail": "HTF verisi sağlanmadı"}],
                overlays=overlays,
            )

        merged_sweeps, ext_pools, by_tf = _prepare_htf_pools(ctx.htf_bars, p)
        # Sadece HTF seviyesinde henüz sonraki mumlarla ihlal edilmemiş geçerli sweep'ler
        valid_htf_sweeps = [s for s in merged_sweeps if s.invalidated_at_idx is None]
        swings_5m_ext = detect_external_swings_4bar(bars, confirm_bars=p.swing_confirm_bars)
        swings_5m_ltf = detect_ltf_swings(bars, k=p.ltf_swing_k)
        swings_5m_idx = [s.idx for s in swings_5m_ltf]
        close_5m_ts = [int(b.timestamp.timestamp()) + 300 for b in bars]

        ready_setup: RecepSetup | None = None
        wait_setup: tuple[HtfSweep, int, LtfSwing] | None = None

        for swp in reversed(valid_htf_sweeps):
            res = _find_msb_trigger_for_sweep(
                bars,
                swings_5m_ltf,
                swp,
                close_5m_ts,
                p,
                n - 1,
                swing_indices=swings_5m_idx,
            )
            if res is None:
                continue
            ext_5m_idx, msb_sw, msb_idx = res
            if msb_idx == -1:
                if wait_setup is None:
                    wait_setup = (swp, ext_5m_idx, msb_sw)
                continue
            if msb_idx != n - 1:
                # MSB geçmiş mumda tetiklendi; taze giriş anı geçti
                continue

            sl = (
                swp.sweep_extreme + p.sl_buffer_atr * atr_now
                if swp.direction == "BEAR"
                else swp.sweep_extreme - p.sl_buffer_atr * atr_now
            )
            risk_dist = abs(live - sl)
            tp_px, tp_kind, tp_rr, tp_ts, near_blocked = _resolve_hybrid_tp(
                direction=swp.direction,
                entry_px=live,
                risk_dist=risk_dist,
                ext_pools=ext_pools,
                at_close_ts=close_5m_ts[-1],
                p=p,
            )
            ready_setup = RecepSetup(
                sweep=swp,
                ext_5m_idx=ext_5m_idx,
                msb_swing=msb_sw,
                msb_level=msb_sw.price,
                msb_idx=msb_idx,
                msb_time=bars[msb_idx].timestamp,
                sl=sl,
                tp_price=tp_px,
                tp_kind=tp_kind,
                tp_rr=tp_rr,
                tp_target_time=tp_ts,
                atr_5m=atr_now,
                blocked_by_near_liq=near_blocked,
            )
            break

        overlays = self._compose_5m_overlays(bars, swings_5m_ext, valid_htf_sweeps, ready_setup, wait_setup, p)

        if ready_setup is None:
            if wait_setup is not None:
                w_swp, _ext_i, w_msb = wait_setup
                return StrategyDecision(
                    strategy_id=self.id,
                    strategy_name=self.name,
                    symbol=ctx.symbol,
                    timeframe=ctx.timeframe,
                    setup=Direction.NONE,
                    score=RECEP_WEIGHTS["htf_sweep"],
                    stage_code="WAIT_ZONE",
                    reason=(
                        f"{w_swp.htf.upper()} {w_swp.direction} sweep aktif ({w_swp.swept_level:.5g}); "
                        f"5M MSB seviyesi ({w_msb.price:.5g}) bekleniyor"
                    ),
                    atr14=atr_now,
                    bar_time=last_bar.timestamp,
                    zone_top=max(w_swp.sweep_extreme, w_msb.price),
                    zone_bottom=min(w_swp.sweep_extreme, w_msb.price),
                    score_breakdown={"htf_sweep": RECEP_WEIGHTS["htf_sweep"], "msb_confirm": 0, "r_tp_valid": 0},
                    checklist=[
                        {"step": f"1. {w_swp.htf.upper()} Dış Sweep", "ok": True, "detail": f"{w_swp.swept_level:.5g} (ekstrem {w_swp.sweep_extreme:.5g})"},
                        {"step": "2. 5M MSB/MSS Kırılımı", "ok": False, "detail": f"Kapanış {'<' if w_swp.direction == 'BEAR' else '>'} {w_msb.price:.5g} bekleniyor"},
                    ],
                    overlays=overlays,
                )

            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=0,
                stage_code="NO_ZONE",
                reason="Aktif geçerli HTF Sweep + 5M MSB kurulumu yok",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                score_breakdown={"htf_sweep": 0, "msb_confirm": 0, "r_tp_valid": 0},
                checklist=[
                    {"step": "1. HTF Dış Sweep", "ok": len(valid_htf_sweeps) > 0, "detail": f"{len(valid_htf_sweeps)} geçerli HTF sweep"},
                    {"step": "2. 5M MSB/MSS", "ok": False, "detail": "Aktif pencere içinde kırılım yok"},
                ],
                overlays=overlays,
            )

        st = ready_setup
        swp = st.sweep
        direction = Direction.SELL if swp.direction == "BEAR" else Direction.BUY
        valid_sl_side = (st.sl > live) if direction == Direction.SELL else (st.sl < live)
        risk_dist = abs(live - st.sl)
        r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.0
        r_ok = valid_sl_side and risk_dist > 0 and (atr_now <= 0 or (p.r_min_atr <= r_atr <= p.r_max_atr))
        tp_ok = not (p.skip_if_tp_blocked and st.blocked_by_near_liq)

        checklist = [
            {
                "step": f"1. {swp.htf.upper()} Dış Yapı Sweep",
                "ok": True,
                "detail": f"{swp.direction} @ {swp.swept_level:.5g} (fitil {swp.sweep_extreme:.5g})",
            },
            {
                "step": "2. 5M MSB/MSS Doğrudan Kırılım",
                "ok": True,
                "detail": f"Kapanış @ {live:.5g} (MSB {st.msb_level:.5g})",
            },
            {
                "step": "3. Yapısal SL & ATR Bandı",
                "ok": r_ok,
                "detail": f"SL {st.sl:.5g} ({r_atr:.2f}×ATR, hedef {p.r_min_atr:g}–{p.r_max_atr:g})",
            },
            {
                "step": "4. Hibrit TP & Likidite Yolu",
                "ok": tp_ok,
                "detail": f"Hedef {st.tp_kind} @ {st.tp_price:.5g} ({st.tp_rr:.2f}R)"
                + (" · Yakın likidite engeli!" if st.blocked_by_near_liq else ""),
            },
        ]

        if not r_ok or not tp_ok:
            stage = "TP_BLOCKED" if (r_ok and not tp_ok) else "R_BAND"
            bd = {
                "htf_sweep": RECEP_WEIGHTS["htf_sweep"],
                "msb_confirm": RECEP_WEIGHTS["msb_confirm"],
                "r_tp_valid": 0,
            }
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=sum(bd.values()),
                stage_code=stage,
                reason=(
                    f"{stage}: Yakın karşı dış likidite (<{p.min_target_rr}R) engeli"
                    if stage == "TP_BLOCKED"
                    else f"{stage}: Yapısal SL mesafesi band dışında ({r_atr:.2f}×ATR)"
                ),
                entry_price=live,
                stop_loss=st.sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                score_breakdown=bd,
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if direction == Direction.BUY else -1.0
        tp2 = live + sign * risk_dist * max(3.5, st.tp_rr * 1.4)
        bd = dict(RECEP_WEIGHTS)
        zkey = (
            f"{ctx.symbol}|{self.id}|{direction.value}|{swp.htf}|"
            f"{swp.bar_open_ts}|{round(st.msb_level, 5)}"
        )
        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=direction,
            score=sum(bd.values()),
            stage_code="READY",
            reason=(
                f"{swp.htf.upper()} Sweep ({swp.swept_level:.5g}) + "
                f"5M MSB ({st.msb_level:.5g}) {direction.value} · TP {st.tp_kind} ({st.tp_rr:.2f}R)"
            ),
            entry_price=live,
            stop_loss=st.sl,
            take_profit_1=st.tp_price,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=max(st.msb_level, swp.sweep_extreme),
            zone_bottom=min(st.msb_level, swp.sweep_extreme),
            score_breakdown=bd,
            checklist=checklist,
            overlays=overlays,
        )

    def make_backtest_signal_fn(
        self,
        bars: list[OHLCVBar],
        req: Any,
        params: dict[str, Any],
        cache: Any,
        *,
        timeframe: str,
        htf_datasets: dict[str, list[OHLCVBar]] | None = None,
    ) -> tuple[Any, Any] | None:
        if timeframe.lower() != "5m" or not htf_datasets:
            return None

        p: RecepHtfMsbParams = self.parse_params(params)  # type: ignore[assignment]
        sym = normalize_symbol(req.symbol)
        atr_5m = cache.atr
        n = len(bars)
        close_5m_ts = [int(b.timestamp.timestamp()) + 300 for b in bars]

        merged_sweeps, ext_pools, by_tf = _prepare_htf_pools(htf_datasets, p)
        if not merged_sweeps:
            return (lambda _i: None), None

        swings_5m_ltf = detect_ltf_swings(bars, k=p.ltf_swing_k)
        swings_5m_idx = [s.idx for s in swings_5m_ltf]
        signals_by_idx: dict[int, tuple[Direction, float, str, str, float]] = {}

        # Her geçerli sweep için O(msb_window) taramayla tam MSB tetik barını bul
        htf_close_lookup: dict[str, list[int]] = {
            tf: [int(b.timestamp.timestamp()) + HTF_SECONDS[tf] for b in seq]
            for tf, (seq, _sw, _swp) in by_tf.items()
        }

        for swp in merged_sweeps:
            start_5m = bisect.bisect_left(close_5m_ts, swp.bar_close_ts)
            if start_5m >= n:
                continue
            res = _find_msb_trigger_for_sweep(
                bars,
                swings_5m_ltf,
                swp,
                close_5m_ts,
                p,
                n - 1,
                swing_indices=swings_5m_idx,
            )
            if res is None:
                continue
            _ext_5m, msb_sw, msb_idx = res
            if msb_idx < 0:
                continue

            # HTF seviyesinde MSB kapanışı anında veya öncesinde sweep ihlali olmadı mı?
            if swp.invalidated_at_idx is not None:
                htf_closes = htf_close_lookup.get(swp.htf)
                if htf_closes and htf_closes[swp.invalidated_at_idx] <= close_5m_ts[msb_idx]:
                    continue

            atr_now = float(atr_5m[msb_idx]) if msb_idx < len(atr_5m) else 0.0
            live = float(bars[msb_idx].close)
            direction = Direction.SELL if swp.direction == "BEAR" else Direction.BUY
            sl = (
                swp.sweep_extreme + p.sl_buffer_atr * atr_now
                if swp.direction == "BEAR"
                else swp.sweep_extreme - p.sl_buffer_atr * atr_now
            )
            if (direction == Direction.SELL and sl <= live) or (direction == Direction.BUY and sl >= live):
                continue
            risk_dist = abs(live - sl)
            r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.0
            if risk_dist <= 0 or (atr_now > 0 and not (p.r_min_atr <= r_atr <= p.r_max_atr)):
                continue

            tp_px, tp_kind, tp_rr, _tp_ts, near_blocked = _resolve_hybrid_tp(
                direction=swp.direction,
                entry_px=live,
                risk_dist=risk_dist,
                ext_pools=ext_pools,
                at_close_ts=close_5m_ts[msb_idx],
                p=p,
            )
            if p.skip_if_tp_blocked and near_blocked:
                continue

            zkey = (
                f"{sym}|{self.id}|{direction.value}|{swp.htf}|"
                f"{swp.bar_open_ts}|{round(msb_sw.price, 5)}"
            )
            reason = (
                f"{swp.htf.upper()} Sweep ({swp.swept_level:.5g}) + "
                f"5M MSB ({msb_sw.price:.5g}) · TP {tp_kind} ({tp_rr:.2f}R)"
            )
            # Çakışan bar olursa 1H veya daha güncel sinyali koru
            if msb_idx not in signals_by_idx or swp.htf == "1h":
                signals_by_idx[msb_idx] = (direction, sl, zkey, reason, tp_px)

        def eval_recep_bt(i: int):
            if i < 40:
                return None
            return signals_by_idx.get(i)

        return eval_recep_bt, None

    def _compose_htf_inspection_overlays(
        self,
        bars: Sequence[OHLCVBar],
        ext_swings: Sequence[ExtSwing],
        valid_sweeps: Sequence[HtfSweep],
        p: RecepHtfMsbParams,
    ) -> dict[str, Any]:
        out = empty_overlays(self.id)
        out["swings"] = [
            {
                "time": int(sw.timestamp.timestamp()),
                "price": round(float(sw.price), 6),
                "direction": "high" if sw.kind == "H" else "low",
                "label": "SH" if sw.kind == "H" else "SL",
            }
            for sw in ext_swings[-40:]
        ]
        for swp in valid_sweeps[-12:]:
            dir_str = "bullish" if swp.direction == "BULL" else "bearish"
            is_active = swp.invalidated_at_idx is None
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": int(swp.swept_swing_time.timestamp()),
                    "end_time": swp.bar_open_ts,
                    "price": round(float(swp.swept_level), 6),
                    "swept": True,
                    "label": f"{swp.htf.upper()} {'SSL' if swp.direction == 'BULL' else 'BSL'} Sweep",
                    "role": "primary",
                    "color": "#f59e0b" if is_active else "rgba(245, 158, 11, 0.78)",
                    "line_style": "dashed",
                    "line_width": 1.6 if is_active else 1.25,
                }
            )
            out["markers"].append(
                {
                    "time": swp.bar_open_ts,
                    "position": "belowBar" if swp.direction == "BULL" else "aboveBar",
                    "shape": "arrowUp" if swp.direction == "BULL" else "arrowDown",
                    "color": "#22c55e" if swp.direction == "BULL" else "#ef4444",
                    "text": f"SWP {swp.htf.upper()}",
                }
            )
        out["layers_meta"] = [
            make_layer_meta("liquidity", "HTF Sweep", default_visible=True, color="amber", count=len(out["liquidity"])),
            make_layer_meta("markers", "SWP Oku", default_visible=True, color="emerald", count=len(out["markers"])),
            make_layer_meta("swings", f"Dış Swing ({p.swing_confirm_bars}m)", default_visible=True, color="rose", count=len(out["swings"])),
        ]
        return out

    def _compose_5m_overlays(
        self,
        bars_5m: Sequence[OHLCVBar],
        swings_5m_ext: Sequence[ExtSwing],
        valid_htf_sweeps: Sequence[HtfSweep],
        ready_setup: RecepSetup | None,
        wait_setup: tuple[HtfSweep, int, LtfSwing] | None,
        p: RecepHtfMsbParams,
    ) -> dict[str, Any]:
        out = empty_overlays(self.id)
        if not bars_5m:
            return out

        first_5m_t = int(bars_5m[0].timestamp.timestamp())
        last_5m_t = int(bars_5m[-1].timestamp.timestamp())
        out["swings"] = [
            {
                "time": int(sw.timestamp.timestamp()),
                "price": round(float(sw.price), 6),
                "direction": "high" if sw.kind == "H" else "low",
                "label": "SH" if sw.kind == "H" else "SL",
            }
            for sw in swings_5m_ext[-40:]
        ]

        if ready_setup is not None:
            st = ready_setup
            swp = st.sweep
            dir_str = "bullish" if swp.direction == "BULL" else "bearish"
            ext_t = int(bars_5m[st.ext_5m_idx].timestamp.timestamp())
            swept_t = max(first_5m_t, int(swp.swept_swing_time.timestamp()))
            msb_ref_t = int(st.msb_swing.timestamp.timestamp())
            msb_t = int(st.msb_time.timestamp())

            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": swept_t,
                    "end_time": ext_t,
                    "price": round(float(swp.swept_level), 6),
                    "swept": True,
                    "label": f"{swp.htf.upper()} {'SSL' if swp.direction == 'BULL' else 'BSL'} Sweep",
                    "role": "primary",
                    "color": "#f59e0b",
                    "line_style": "dashed",
                    "line_width": 1.6,
                }
            )
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": ext_t,
                    "end_time": last_5m_t,
                    "price": round(float(swp.sweep_extreme), 6),
                    "swept": False,
                    "label": "Sweep Ekstremi (SL Ref)",
                    "role": "primary",
                    "color": "#d946ef",
                    "line_style": "solid",
                    "line_width": 1.4,
                }
            )
            if st.tp_target_time is not None:
                tp_start = max(first_5m_t, int(st.tp_target_time.timestamp()))
                tp_end = max(last_5m_t + 300 * 8, tp_start + 300 * 8)
                out["liquidity"].append(
                    {
                        "kind": "liquidity",
                        "direction": "neutral",
                        "start_time": tp_start,
                        "end_time": tp_end,
                        "price": round(float(st.tp_price), 6),
                        "swept": False,
                        "label": f"Hedef {st.tp_kind} ({st.tp_rr:.1f}R)",
                        "role": "primary",
                        "color": "#10b981",
                        "line_style": "dotted",
                        "line_width": 1.4,
                    }
                )
            out["bos_choch"].append(
                {
                    "kind": "choch",
                    "direction": dir_str,
                    "start_time": msb_ref_t,
                    "end_time": msb_t,
                    "price": round(float(st.msb_level), 6),
                    "label": "5M MSB+" if swp.direction == "BULL" else "5M MSB-",
                    "role": "primary",
                    "color": "#38bdf8",
                    "line_style": "solid",
                    "line_width": 1.8,
                }
            )
            out["markers"].append(
                {
                    "time": ext_t,
                    "position": "belowBar" if swp.direction == "BULL" else "aboveBar",
                    "shape": "arrowUp" if swp.direction == "BULL" else "arrowDown",
                    "color": "#f59e0b",
                    "text": f"SWP {swp.htf.upper()}",
                }
            )
            out["markers"].append(
                {
                    "time": msb_t,
                    "position": "belowBar" if swp.direction == "BULL" else "aboveBar",
                    "shape": "arrowUp" if swp.direction == "BULL" else "arrowDown",
                    "color": "#22c55e" if swp.direction == "BULL" else "#ef4444",
                    "text": "MSB",
                }
            )
            out["suppress_setup_zone_box"] = True
        elif wait_setup is not None:
            w_swp, ext_i, w_msb = wait_setup
            dir_str = "bullish" if w_swp.direction == "BULL" else "bearish"
            ext_t = int(bars_5m[ext_i].timestamp.timestamp())
            swept_t = max(first_5m_t, int(w_swp.swept_swing_time.timestamp()))
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": swept_t,
                    "end_time": max(ext_t, swept_t + 300),
                    "price": round(float(w_swp.swept_level), 6),
                    "swept": True,
                    "label": f"{w_swp.htf.upper()} {'SSL' if w_swp.direction == 'BULL' else 'BSL'} Sweep",
                    "role": "primary",
                    "color": "#f59e0b",
                    "line_style": "dashed",
                    "line_width": 1.5,
                }
            )
            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": ext_t,
                    "end_time": max(last_5m_t, ext_t + 300),
                    "price": round(float(w_swp.sweep_extreme), 6),
                    "swept": False,
                    "label": "Sweep Ekstremi (SL Ref)",
                    "role": "primary",
                    "color": "#d946ef",
                    "line_style": "solid",
                    "line_width": 1.3,
                }
            )
            out["bos_choch"].append(
                {
                    "kind": "choch",
                    "direction": dir_str,
                    "start_time": int(w_msb.timestamp.timestamp()),
                    "end_time": max(last_5m_t, int(w_msb.timestamp.timestamp()) + 300),
                    "price": round(float(w_msb.price), 6),
                    "label": "5M MSB Hedef",
                    "role": "primary",
                    "color": "#38bdf8",
                    "line_style": "dashed",
                    "line_width": 1.5,
                }
            )
            out["markers"].append(
                {
                    "time": ext_t,
                    "position": "belowBar" if w_swp.direction == "BULL" else "aboveBar",
                    "shape": "arrowUp" if w_swp.direction == "BULL" else "arrowDown",
                    "color": "#f59e0b",
                    "text": f"SWP {w_swp.htf.upper()}",
                }
            )
            out["suppress_setup_zone_box"] = True
        else:
            visible_swps = [s for s in valid_htf_sweeps if s.bar_close_ts >= first_5m_t][-3:]
            for idx_s, swp in enumerate(visible_swps):
                dir_str = "bullish" if swp.direction == "BULL" else "bearish"
                is_latest = idx_s == len(visible_swps) - 1
                start_t = max(first_5m_t, int(swp.swept_swing_time.timestamp()))
                end_t = min(last_5m_t, max(swp.bar_open_ts, swp.bar_close_ts - 300))
                if end_t <= start_t:
                    end_t = min(last_5m_t, start_t + 300)
                if end_t <= start_t:
                    continue
                out["liquidity"].append(
                    {
                        "kind": "liquidity",
                        "direction": dir_str,
                        "start_time": start_t,
                        "end_time": end_t,
                        "price": round(float(swp.swept_level), 6),
                        "swept": True,
                        "label": f"{swp.htf.upper()} {'SSL' if swp.direction == 'BULL' else 'BSL'} Sweep",
                        "role": "primary" if is_latest else "context",
                        "color": "#f59e0b" if is_latest else "rgba(250, 204, 21, 0.55)",
                        "line_style": "dashed",
                        "line_width": 1.4 if is_latest else 1.0,
                    }
                )
                if is_latest:
                    mk_t = min(last_5m_t, max(first_5m_t, swp.bar_open_ts))
                    out["markers"].append(
                        {
                            "time": mk_t,
                            "position": "belowBar" if swp.direction == "BULL" else "aboveBar",
                            "shape": "arrowUp" if swp.direction == "BULL" else "arrowDown",
                            "color": "#f59e0b",
                            "text": f"SWP {swp.htf.upper()}",
                        }
                    )

        out["layers_meta"] = [
            make_layer_meta("liquidity", "HTF Sweep & Hedef", default_visible=True, color="amber", count=len(out["liquidity"])),
            make_layer_meta("bos", "5M MSB/MSS", default_visible=True, color="blue", count=len(out["bos_choch"])),
            make_layer_meta("markers", "SWP / MSB", default_visible=True, color="emerald", count=len(out["markers"])),
            make_layer_meta("swings", f"Dış Swing ({p.swing_confirm_bars}m)", default_visible=True, color="rose", count=len(out["swings"])),
        ]
        return out
