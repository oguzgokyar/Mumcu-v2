"""Strateji 5: SMC Full Suite (joshyattridge/smart-money-concepts Tam Paket Confluence).

joshyattridge/smart-money-concepts kütüphanesindeki tüm 8 göstergenin sıfır look-ahead
(nedensel) kurumsal birleşim (confluence) stratejisi:
1. smc.swing_highs_lows : Onaylı swing yüksek/düşük noktaları (i + swing_length < n)
2. smc.bos_choch        : Piyasa yapısı kırılımı (BOS / CHoCH) -> ana yön (bias)
3. smc.ob               : Kurumsal Order Block (OBVolume & Percentage güç filtresi)
4. smc.fvg              : Fair Value Gap (join_consecutive destekli taze boşluklar)
5. smc.liquidity        : Likidite havuzları (EQH/EQL) ve stop süpürme (Swept) teyidi
6. smc.retracements     : Discount/Premium (%50+) ve OTE (%61.8-%79) geri çekilme filtresi
7. smc.previous_high_low: Üst zaman dilimi (4h / 1D / 1W) önceki tepe/dip bağlamı
8. smc.sessions         : ICT Seans & Killzone zamanlama filtresi / puanlaması
"""

from __future__ import annotations

from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from app.backend.common.types import Direction, StrategyDecision
from app.backend.engine.smc_causal import (
    build_smc_confluence_overlay_lines,
    compute_smc_overlays,
    compute_smc_previous_hl,
    compute_smc_retracements,
    compute_smc_sessions,
    is_in_smc_session_utc,
)
from app.backend.strategies.base import (
    BaseStrategy,
    StrategyContext,
    empty_overlays,
    make_layer_meta,
    tag_overlay_item,
)


class SmcFullSuiteParams(BaseModel):
    swing_length: int = Field(
        default=5,
        ge=2,
        le=30,
        title="Swing Uzunluğu",
        description="smc.swing_highs_lows için sol/sağ mum sayısı",
    )
    bos_lookback_bars: int = Field(
        default=40,
        ge=5,
        le=150,
        title="Yapı Kırılım Penceresi",
        description="Son onaylı BOS/CHoCH kırılımının en fazla kaç mum önce olabileceği",
    )
    poi_mode: Literal["ob_or_fvg", "ob_and_fvg", "ob_only"] = Field(
        default="ob_or_fvg",
        title="POI Bölge Modu",
        description="ob_or_fvg: OB veya FVG (ikisi birden +bonus); ob_and_fvg: Çakışan OB+FVG; ob_only: Yalnızca OB",
    )
    join_consecutive_fvg: bool = Field(
        default=True,
        title="Ardışık FVG Birleştir",
        description="smc.fvg(join_consecutive=True) ile ardışık boşlukları birleştirir",
    )
    min_ob_strength_pct: float = Field(
        default=15.0,
        ge=0.0,
        le=95.0,
        title="Min OB Gücü (%)",
        description="smc.ob() Percentage (hacim dengesi) minimum eşiği",
    )
    min_retracement_pct: float = Field(
        default=50.0,
        ge=0.0,
        le=85.0,
        title="Min Geri Çekilme (%)",
        description="smc.retracements() Discount/Premium eşiği (%50 = Equilibrium, %61.8 = OTE)",
    )
    max_retracement_pct: float = Field(
        default=95.0,
        ge=55.0,
        le=100.0,
        title="Max Geri Çekilme (%)",
        description="Swing ekstremine yaklaşma üst sınırı (%)",
    )
    htf_timeframe: Literal["4h", "1D", "1W"] = Field(
        default="1D",
        title="HTF Önceki Tepe/Dip",
        description="smc.previous_high_low() için üst zaman dilimi (4h, 1D, 1W)",
    )
    session_filter: Literal[
        "All",
        "Killzones",
        "London open kill zone",
        "New York kill zone",
        "London",
        "New York",
        "Asian kill zone",
    ] = Field(
        default="All",
        title="Seans / Killzone Filtresi",
        description="smc.sessions() aktif seans kuralı (All = engellemez, Killzone bonus puan verir)",
    )
    require_liquidity_sweep: bool = Field(
        default=False,
        title="Likidite Sweep Şartı",
        description="True ise yakın pencerede smc.liquidity() süpürmesi olmadan giriş açmaz",
    )
    min_confluence_score: int = Field(
        default=70,
        ge=50,
        le=95,
        title="Min Confluence Skoru",
        description="READY sinyali için gereken minimum toplam birleşim puanı",
    )
    zone_pad_atr: float = Field(
        default=0.25,
        ge=0.0,
        le=1.5,
        title="POI Toleransı (ATR)",
        description="Fiyatın OB/FVG bölgesine temas toleransı",
    )
    sl_buffer_atr: float = Field(
        default=0.35,
        ge=0.05,
        le=2.0,
        title="SL Tamponu (ATR)",
        description="POI kenarı ötesine eklenen ATR stop tamponu",
    )
    r_min_atr: float = Field(default=0.5, ge=0.1, le=5.0, title="Min Risk (ATR)")
    r_max_atr: float = Field(default=4.5, ge=1.0, le=12.0, title="Max Risk (ATR)")


def _zones_overlap(top_a: float, bot_a: float, top_b: float, bot_b: float, tol: float) -> bool:
    return min(top_a, top_b) + tol >= max(bot_a, bot_b)


def _select_poi(
    active_obs: list[dict[str, Any]],
    active_fvgs: list[dict[str, Any]],
    live: float,
    pad: float,
    atr_now: float,
    poi_mode: str,
) -> tuple[dict[str, Any] | None, bool, bool]:
    """
    Seçilen POI (zone_top, zone_bottom, start_time, label, kind) ile
    (in_zone, has_ob_fvg_confluence) döndürür.
    """
    overlap_tol = max(0.0, atr_now * 0.5)

    # OB + FVG çakışan çiftleri belirle
    confluent_pairs: list[dict[str, Any]] = []
    for ob in active_obs:
        for fvg in active_fvgs:
            if _zones_overlap(ob["top"], ob["bottom"], fvg["top"], fvg["bottom"], overlap_tol):
                confluent_pairs.append(
                    {
                        "kind": "OB+FVG",
                        "label": f"{ob['label']}+{fvg['label']}",
                        "top": max(float(ob["top"]), float(fvg["top"])),
                        "bottom": min(float(ob["bottom"]), float(fvg["bottom"])),
                        "start_time": int(ob["start_time"]),
                        "index": max(int(ob["index"]), int(fvg["index"])),
                        "confluence": True,
                    }
                )

    candidates: list[dict[str, Any]] = []
    if poi_mode == "ob_and_fvg":
        candidates = confluent_pairs
    elif poi_mode == "ob_only":
        candidates = [
            {
                "kind": "OB",
                "label": str(ob["label"]),
                "top": float(ob["top"]),
                "bottom": float(ob["bottom"]),
                "start_time": int(ob["start_time"]),
                "index": int(ob["index"]),
                "confluence": any(
                    _zones_overlap(ob["top"], ob["bottom"], f["top"], f["bottom"], overlap_tol)
                    for f in active_fvgs
                ),
            }
            for ob in active_obs
        ]
    else:  # ob_or_fvg
        # Öncelik: OB+FVG birleşimi, sonra tekil OB ve FVG
        candidates.extend(confluent_pairs)
        for ob in active_obs:
            candidates.append(
                {
                    "kind": "OB",
                    "label": str(ob["label"]),
                    "top": float(ob["top"]),
                    "bottom": float(ob["bottom"]),
                    "start_time": int(ob["start_time"]),
                    "index": int(ob["index"]),
                    "confluence": False,
                }
            )
        for fvg in active_fvgs:
            candidates.append(
                {
                    "kind": "FVG",
                    "label": str(fvg["label"]),
                    "top": float(fvg["top"]),
                    "bottom": float(fvg["bottom"]),
                    "start_time": int(fvg["start_time"]),
                    "index": int(fvg["index"]),
                    "confluence": False,
                }
            )

    if not candidates:
        return None, False, False

    touched = [c for c in candidates if (c["bottom"] - pad) <= live <= (c["top"] + pad)]
    if touched:
        # Çakışan OB+FVG çiftine öncelik ver, ardından en güncel bölgeyi seç
        touched.sort(key=lambda c: (1 if c["confluence"] else 0, c["index"]))
        best = touched[-1]
        return best, True, bool(best["confluence"])

    # Temas yoksa en güncel/en yüksek kaliteli bölgeyi WAIT_ZONE için seç
    candidates.sort(key=lambda c: (1 if c["confluence"] else 0, c["index"]))
    best = candidates[-1]
    return best, False, bool(best["confluence"])


def _compute_live_retracement(
    all_swings: list[dict[str, Any]],
    ret_df: Any,
    bias_dir: Direction,
    live: float,
) -> tuple[float | None, float | None, float | None]:
    """
    Onaylı swing aralığından ve smc.retracements() çıktısından nedensel geri çekilme (%)
    ve (swing_low, swing_high) aralığını hesaplar.
    """
    last_hi: float | None = None
    last_lo: float | None = None
    for sw in all_swings:
        if sw["direction"] == "high":
            last_hi = float(sw["price"])
        else:
            last_lo = float(sw["price"])

    if last_hi is not None and last_lo is not None and last_hi > last_lo:
        span = last_hi - last_lo
        if bias_dir == Direction.BUY:
            pct = ((last_hi - live) / span) * 100.0
        else:
            pct = ((live - last_lo) / span) * 100.0
        return round(float(pct), 1), last_lo, last_hi

    if ret_df is not None and len(ret_df) > 0:
        r_dir = int(ret_df["Direction"].iloc[-1])
        r_cur = float(ret_df["CurrentRetracement%"].iloc[-1])
        if (bias_dir == Direction.BUY and r_dir == 1) or (bias_dir == Direction.SELL and r_dir == -1):
            return round(r_cur, 1), last_lo, last_hi

    return None, last_lo, last_hi


class SmcFullSuiteStrategy(BaseStrategy):
    id = "smc_full_suite"
    name = "SMC Full Suite (Repo Confluence)"
    description = (
        "joshyattridge/smart-money-concepts reposunun tüm 8 göstergesini (Swing, BOS/CHoCH, "
        "Order Block, FVG, Likidite, OTE Retracement, HTF Previous High/Low ve Killzone Seansları) "
        "birleştiren kurumsal sıfır look-ahead SMC stratejisi."
    )
    category = "SMC Tam Paket"
    recommended_timeframe = "1h"
    recommended_timeframes = ["1h", "15m", "4h"]
    required_indicators = [
        "swing_highs_lows",
        "bos_choch",
        "ob",
        "fvg",
        "liquidity",
        "retracements",
        "previous_high_low",
        "sessions",
    ]
    params_model = SmcFullSuiteParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: SmcFullSuiteParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)

        min_bars = max(45, p.swing_length * 2 + 12)
        if n < min_bars:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                stage_code="NO_DATA",
                reason=f"Yetersiz kapanmış mum verisi ({n}/{min_bars})",
                checklist=[{"step": "Veri Yeterliliği", "ok": False, "detail": f"{n}/{min_bars} mum"}],
            )

        cache_key = (p.swing_length, p.join_consecutive_fvg)
        bundle = ctx.smc_cache.get(cache_key)
        if bundle is None:
            bundle = compute_smc_overlays(
                bars,
                swing_length=p.swing_length,
                join_consecutive_fvg=p.join_consecutive_fvg,
            )
            ctx.smc_cache[cache_key] = bundle

        df = bundle["df"]
        atr_list = bundle["atr"]
        atr_now = float(atr_list[-1]) if atr_list else 0.0
        last_bar = bars[-1]
        live = ctx.live_price if ctx.live_price > 0 else last_bar.close
        overlays = bundle.get("overlays") or {}

        all_bos = bundle.get("all_bos_choch") or []
        all_obs = bundle.get("all_obs") or []
        all_fvgs = bundle.get("all_fvgs") or []
        all_swings = bundle.get("all_swings") or []
        all_liq = bundle.get("all_liquidity") or []

        # 1. Piyasa Yapısı (smc.bos_choch)
        recent_bos = [b for b in all_bos if (n - 1 - b["broken_index"]) <= p.bos_lookback_bars]
        if not recent_bos:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=10,
                stage_code="NO_ZONE",
                reason="Son pencerede onaylı BOS/CHoCH kırılımı yok",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[
                    {"step": "Piyasa Yapısı (BOS/CHoCH)", "ok": False, "detail": f"Son {p.bos_lookback_bars} mumda kırılım yok"},
                ],
                overlays=overlays,
            )

        latest_bos = recent_bos[-1]
        bias_str = str(latest_bos["direction"])
        bias_dir = Direction.BUY if bias_str == "bullish" else Direction.SELL
        score_breakdown: dict[str, int] = {"structure": 25}

        # 2. Kurumsal POI: Order Block (smc.ob) & Fair Value Gap (smc.fvg)
        max_poi_age = p.bos_lookback_bars + 25
        active_obs = [
            ob
            for ob in all_obs
            if ob["direction"] == bias_str
            and not ob["mitigated"]
            and (n - 1 - ob["index"]) <= max_poi_age
            and float(ob.get("strength", 0.0)) >= p.min_ob_strength_pct
        ]
        active_fvgs = [
            f
            for f in all_fvgs
            if f["direction"] == bias_str
            and not f["mitigated"]
            and (n - 1 - f["index"]) <= max_poi_age
            and (atr_now <= 0 or (f["top"] - f["bottom"]) >= 0.15 * atr_now)
        ]

        pad = p.zone_pad_atr * atr_now
        poi, in_zone, has_ob_fvg = _select_poi(active_obs, active_fvgs, live, pad, atr_now, p.poi_mode)

        if poi is None:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=25,
                stage_code="NO_ZONE",
                reason=f"{latest_bos['label']} yönünde aktif POI ({p.poi_mode}) bulunamadı",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                score_breakdown=score_breakdown,
                checklist=[
                    {"step": "Piyasa Yapısı (BOS/CHoCH)", "ok": True, "detail": f"{latest_bos['label']} @ {latest_bos['price']:.5g}"},
                    {"step": f"Kurumsal POI ({p.poi_mode})", "ok": False, "detail": f"{len(active_obs)} OB / {len(active_fvgs)} FVG"},
                ],
                overlays=overlays,
            )

        zone_top = float(poi["top"])
        zone_bottom = float(poi["bottom"])
        score_breakdown["poi_zone"] = 20
        if has_ob_fvg:
            score_breakdown["ob_fvg_confluence"] = 10

        # 3. Retracement / Discount-Premium / OTE (smc.retracements)
        ret_df = compute_smc_retracements(df, bundle.get("swing_df"), swing_length=p.swing_length)
        retrace_pct, sw_lo, sw_hi = _compute_live_retracement(all_swings, ret_df, bias_dir, live)
        retrace_ok = True
        in_ote = False
        if retrace_pct is not None:
            retrace_ok = p.min_retracement_pct <= retrace_pct <= p.max_retracement_pct
            in_ote = 61.8 <= retrace_pct <= 79.0
        elif p.min_retracement_pct > 0:
            retrace_ok = False

        if retrace_ok:
            score_breakdown["retracement_dp"] = 10
            if in_ote:
                score_breakdown["ote_bonus"] = 5

        # 4. Likidite Havuzu & Sweep Teyidi (smc.liquidity)
        recent_liq = [
            lq
            for lq in all_liq
            if (n - 1 - (lq["swept_index"] or lq["end_index"])) <= max_poi_age
        ]
        has_swept = any(lq["swept"] for lq in recent_liq)
        if has_swept:
            score_breakdown["liquidity"] = 10
        elif recent_liq:
            score_breakdown["liquidity"] = 5
        liq_ok = (not p.require_liquidity_sweep) or has_swept

        # 5. Üst Zaman Dilimi Previous High/Low (smc.previous_high_low)
        phl_df = compute_smc_previous_hl(df, time_frame=p.htf_timeframe)
        htf_ok = True
        htf_detail = f"Prev {p.htf_timeframe} H/L veri bekleniyor"
        if phl_df is not None and len(phl_df) == n:
            ph_val = float(phl_df["PreviousHigh"].iloc[-1])
            pl_val = float(phl_df["PreviousLow"].iloc[-1])
            brk_hi = int(phl_df["BrokenHigh"].iloc[-1])
            brk_lo = int(phl_df["BrokenLow"].iloc[-1])
            if not np.isnan(ph_val) and not np.isnan(pl_val):
                if bias_dir == Direction.BUY:
                    room_ok = (live < ph_val - 0.1 * atr_now) or (brk_hi == 1)
                    htf_ok = room_ok
                    htf_detail = (
                        f"Prev {p.htf_timeframe} H:{ph_val:.5g} / L:{pl_val:.5g} "
                        f"({'kırılım devam' if brk_hi else ('hedefe alan var' if room_ok else 'HTF dirence yakın')})"
                    )
                else:
                    room_ok = (live > pl_val + 0.1 * atr_now) or (brk_lo == 1)
                    htf_ok = room_ok
                    htf_detail = (
                        f"Prev {p.htf_timeframe} H:{ph_val:.5g} / L:{pl_val:.5g} "
                        f"({'kırılım devam' if brk_lo else ('hedefe alan var' if room_ok else 'HTF desteğe yakın')})"
                    )
                if htf_ok:
                    score_breakdown["htf_phl"] = 5

        # 6. ICT Seans / Killzone (smc.sessions)
        in_requested_session = is_in_smc_session_utc(last_bar.timestamp, p.session_filter)
        in_killzone = is_in_smc_session_utc(last_bar.timestamp, "Killzones")
        if p.session_filter not in ("All", "Killzones"):
            # Kütüphanenin smc.sessions çıktısını da doğrula (tam repo paritesi)
            sess_df = compute_smc_sessions(df.iloc[-24:], session=p.session_filter)
            if sess_df is not None and len(sess_df) > 0:
                in_requested_session = bool(int(sess_df["Active"].iloc[-1]) == 1)
        if in_killzone or (p.session_filter != "All" and in_requested_session):
            score_breakdown["session_kz"] = 5

        zone_name = "Discount" if bias_dir == Direction.BUY else "Premium"
        checklist = [
            {
                "step": "Piyasa Yapısı (BOS/CHoCH)",
                "ok": True,
                "detail": f"{latest_bos['label']} @ {latest_bos['price']:.5g}",
            },
            {
                "step": f"Kurumsal POI ({poi['label']})",
                "ok": in_zone,
                "detail": (
                    f"Fiyat bölgede ({zone_bottom:.5g}–{zone_top:.5g})"
                    if in_zone
                    else f"Temas bekleniyor ({zone_bottom:.5g}–{zone_top:.5g})"
                ),
            },
            {
                "step": f"Retracement / {zone_name} (OTE)",
                "ok": retrace_ok,
                "detail": (
                    f"%{retrace_pct:.1f}{' · OTE!' if in_ote else ''} (hedef %{p.min_retracement_pct:g}–%{p.max_retracement_pct:g})"
                    if retrace_pct is not None
                    else "Onaylı swing aralığı bekleniyor"
                ),
            },
            {
                "step": "Likidite & Sweep (smc.liquidity)",
                "ok": bool(recent_liq) if not p.require_liquidity_sweep else has_swept,
                "detail": "Likidite süpürüldü (Swept)" if has_swept else (f"{len(recent_liq)} likidite havuzu" if recent_liq else "Yakın likidite yok"),
            },
            {
                "step": f"HTF Önceki Tepe/Dip ({p.htf_timeframe})",
                "ok": htf_ok,
                "detail": htf_detail,
            },
            {
                "step": f"Seans / Killzone ({p.session_filter})",
                "ok": in_requested_session,
                "detail": (
                    "Killzone aktif" if in_killzone else ("Seans aktif" if in_requested_session else "Seans dışı")
                ),
            },
        ]

        if in_zone:
            score_breakdown["poi_touch"] = 10

        raw_score = min(100, sum(score_breakdown.values()))

        # Zorunlu kapı kontrolleri -> WAIT_ZONE
        if not liq_ok:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=min(60, raw_score),
                stage_code="WAIT_ZONE",
                reason="Likidite süpürmesi (Sweep) teyidi bekleniyor",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown=score_breakdown,
                checklist=checklist,
                overlays=overlays,
            )

        if not in_requested_session:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=min(60, raw_score),
                stage_code="WAIT_ZONE",
                reason=f"{p.session_filter} seansı bekleniyor",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown=score_breakdown,
                checklist=checklist,
                overlays=overlays,
            )

        if not in_zone or not retrace_ok:
            wait_parts = []
            if not in_zone:
                wait_parts.append(f"{poi['label']} teması")
            if not retrace_ok:
                wait_parts.append(f"{zone_name} (≥%{p.min_retracement_pct:g}) geri çekilmesi")
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=min(65, raw_score),
                stage_code="WAIT_ZONE",
                reason=f"{bias_dir.value} yapısı hazır · {' ve '.join(wait_parts)} bekleniyor",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown=score_breakdown,
                checklist=checklist,
                overlays=overlays,
            )

        # 7. Yapısal SL & Risk/ATR Bandı
        buf = p.sl_buffer_atr * atr_now
        sl = (zone_bottom - buf) if bias_dir == Direction.BUY else (zone_top + buf)
        risk_dist = abs(live - sl)
        r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
        r_ok = risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr
        checklist.append(
            {
                "step": "Yapısal SL & Risk/ATR Bandı",
                "ok": r_ok,
                "detail": f"{r_atr:.2f}×ATR (hedef {p.r_min_atr}-{p.r_max_atr})",
            }
        )

        if not r_ok:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=min(68, raw_score),
                stage_code="R_BAND",
                reason=f"Yapısal SL mesafesi ATR bandı dışında ({r_atr:.2f}×ATR)",
                entry_price=live,
                stop_loss=sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown=score_breakdown,
                checklist=checklist,
                overlays=overlays,
            )

        if raw_score < p.min_confluence_score:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=raw_score,
                stage_code="WAIT_ZONE",
                reason=f"Confluence skoru yetersiz ({raw_score}/{p.min_confluence_score})",
                entry_price=live,
                stop_loss=sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown=score_breakdown,
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if bias_dir == Direction.BUY else -1.0
        tp1 = live + sign * risk_dist * ctx.tp_r_multiple
        tp2 = live + sign * risk_dist * max(3.5, ctx.tp_r_multiple * 1.8)
        zkey = (
            f"{ctx.symbol}|{self.id}|{bias_dir.value}|{poi['start_time']}|"
            f"{round(zone_top, 5)}|{round(zone_bottom, 5)}"
        )

        tags = [str(latest_bos["label"]), str(poi["label"])]
        if retrace_pct is not None:
            tags.append(f"OTE %{retrace_pct:.0f}" if in_ote else f"Ret %{retrace_pct:.0f}")
        if has_swept:
            tags.append("Sweep")
        if in_killzone:
            tags.append("KZ")

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=bias_dir,
            score=raw_score,
            stage_code="READY",
            reason=f"SMC Full Suite ({bias_dir.value}): " + " + ".join(tags),
            entry_price=live,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=zone_top,
            zone_bottom=zone_bottom,
            score_breakdown=score_breakdown,
            checklist=checklist,
            overlays=overlays,
        )

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        """SMC Full Suite'in kendi parametreleriyle (swing_length, join_consecutive_fvg, poi_mode, HTF) filtrelenmiş overlay'leri."""
        p: SmcFullSuiteParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        out = empty_overlays(self.id)
        bars = ctx.bars
        n = len(bars)

        if n >= max(45, p.swing_length * 2 + 12):
            cache_key = (p.swing_length, p.join_consecutive_fvg)
            bundle = ctx.smc_cache.get(cache_key)
            if bundle is None:
                bundle = compute_smc_overlays(
                    bars,
                    swing_length=p.swing_length,
                    join_consecutive_fvg=p.join_consecutive_fvg,
                )
                ctx.smc_cache[cache_key] = bundle

            atr_list = bundle["atr"]
            atr_now = float(atr_list[-1]) if atr_list else 0.0
            live = ctx.live_price if ctx.live_price > 0 else bars[-1].close
            all_bos = bundle.get("all_bos_choch") or []
            all_obs = bundle.get("all_obs") or []
            all_fvgs = bundle.get("all_fvgs") or []
            all_liq = bundle.get("all_liquidity") or []
            raw_ov = bundle.get("overlays") or {}

            recent_bos = [b for b in all_bos if (n - 1 - b["broken_index"]) <= p.bos_lookback_bars]
            latest_bos = recent_bos[-1] if recent_bos else None
            bias_str = latest_bos["direction"] if latest_bos is not None else None

            out["bos_choch"] = [
                tag_overlay_item(
                    b,
                    role="primary" if (latest_bos is not None and b is latest_bos) else "context",
                    line_style="solid" if (latest_bos is not None and b is latest_bos) else "dashed",
                    line_width=1.8 if (latest_bos is not None and b is latest_bos) else 1.0,
                )
                for b in all_bos[-3:]
            ]

            active_obs = [
                ob
                for ob in all_obs
                if not ob["mitigated"]
                and (bias_str is None or ob["direction"] == bias_str)
                and (n - 1 - ob["index"]) <= p.bos_lookback_bars * 2
                and float(ob.get("strength", 0.0) or 0.0) >= p.min_ob_strength_pct
            ]
            active_fvgs = (
                []
                if p.poi_mode == "ob_only"
                else [
                    f
                    for f in all_fvgs
                    if not f["mitigated"]
                    and (bias_str is None or f["direction"] == bias_str)
                    and (n - 1 - f["index"]) <= p.bos_lookback_bars * 2
                ]
            )

            pad = p.zone_pad_atr * atr_now
            poi, _, _ = _select_poi(active_obs, active_fvgs, live, pad, atr_now, p.poi_mode)

            ob_pool = active_obs[-4:]
            out["obs"] = [
                tag_overlay_item(
                    ob,
                    role="primary"
                    if (
                        poi is not None
                        and "OB" in str(poi.get("kind", ""))
                        and abs(float(ob["top"]) - float(poi["top"])) <= max(1e-6, atr_now * 0.6)
                        and abs(float(ob["bottom"]) - float(poi["bottom"])) <= max(1e-6, atr_now * 0.6)
                    )
                    else "context",
                    line_style="solid" if poi is not None else "dashed",
                )
                for ob in ob_pool
            ]

            fvg_pool = active_fvgs[-4:]
            out["fvgs"] = [
                tag_overlay_item(
                    f,
                    role="primary"
                    if (
                        poi is not None
                        and "FVG" in str(poi.get("kind", ""))
                        and abs(float(f["top"]) - float(poi["top"])) <= max(1e-6, atr_now * 0.6)
                        and abs(float(f["bottom"]) - float(poi["bottom"])) <= max(1e-6, atr_now * 0.6)
                    )
                    else "context",
                    line_style="solid" if poi is not None else "dashed",
                )
                for f in fvg_pool
            ]

            recent_liq = [
                lq
                for lq in all_liq
                if (n - 1 - (lq["swept_index"] or lq["end_index"])) <= p.bos_lookback_bars * 2
            ][-4:]
            out["liquidity"] = [
                tag_overlay_item(
                    lq,
                    role="primary" if lq.get("swept") else "context",
                    line_width=1.5 if lq.get("swept") else 1.0,
                )
                for lq in recent_liq
            ]
            out["indicator_lines"] = build_smc_confluence_overlay_lines(
                bars,
                htf_timeframe=p.htf_timeframe,
                swing_length=p.swing_length,
            )
            out["swings"] = list(raw_ov.get("swings") or [])[-24:]
            out["suppress_setup_zone_box"] = poi is not None

        meta = [
            make_layer_meta("bos", "BOS/CHoCH", default_visible=True, color="emerald", count=len(out["bos_choch"])),
            make_layer_meta("ob", "OB", default_visible=True, color="cyan", count=len(out["obs"])),
        ]
        if p.poi_mode != "ob_only":
            meta.append(make_layer_meta("fvg", "FVG", default_visible=True, color="purple", count=len(out["fvgs"])))
        meta.extend(
            [
                make_layer_meta("liquidity", "Likidite", default_visible=True, color="amber", count=len(out["liquidity"])),
                make_layer_meta("indicators", f"HTF {p.htf_timeframe}", default_visible=True, color="sky", count=len(out["indicator_lines"])),
                make_layer_meta("swings", f"Swing ({p.swing_length})", default_visible=False, color="rose", count=len(out["swings"])),
            ]
        )
        out["layers_meta"] = meta
        return out
