"""Strateji 1: BOS/CHoCH + FVG Retest.

Akış (sıfır look-ahead):
1. Kapanmış mumlarda smartmoneyconcepts ile onaylı BOS/CHoCH yönünü bul.
2. Kırılım yönünde taze (mitigated olmayan) FVG bölgesini tespit et.
3. Fiyat FVG bölgesine geri çekildiğinde (veya bölge eşiğine geldiğinde) yapısal SL + R:R TP üret.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.backend.common.types import Direction, StrategyDecision
from app.backend.engine.smc_causal import compute_smc_overlays
from app.backend.strategies.base import (
    BaseStrategy,
    StrategyContext,
    empty_overlays,
    make_layer_meta,
    tag_overlay_item,
)


class BosFvgParams(BaseModel):
    swing_length: int = Field(default=5, ge=2, le=30, title="Swing Uzunluğu", description="Swing High/Low için sol/sağ mum sayısı")
    bos_lookback_bars: int = Field(default=35, ge=5, le=120, title="BOS Bakış Penceresi", description="Son yapı kırılımının en fazla kaç mum önce olabileceği")
    fvg_min_gap_atr: float = Field(default=0.2, ge=0.05, le=2.0, title="Min FVG (ATR)", description="FVG boşluğunun minimum ATR oranı")
    zone_pad_atr: float = Field(default=0.25, ge=0.0, le=1.5, title="Bölge Toleransı (ATR)", description="Fiyatın FVG bölgesine yaklaşma toleransı")
    sl_buffer_atr: float = Field(default=0.35, ge=0.05, le=2.0, title="SL Tamponu (ATR)", description="FVG kenarı ötesine eklenen ATR tamponu")
    r_min_atr: float = Field(default=0.5, ge=0.1, le=5.0, title="Min Risk (ATR)")
    r_max_atr: float = Field(default=4.5, ge=1.0, le=12.0, title="Max Risk (ATR)")


class BosFvgRetestStrategy(BaseStrategy):
    id = "bos_fvg_retest"
    name = "BOS/CHoCH + FVG Retest"
    description = "Onaylı yapı kırılımı (BOS/CHoCH) yönünde oluşan taze Fair Value Gap bölgesine geri çekilme stratejisi."
    category = "SMC Yapı"
    recommended_timeframe = "15m"
    recommended_timeframes = ["15m", "1h"]
    required_indicators = ["swing_highs_lows", "bos_choch", "fvg"]
    params_model = BosFvgParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: BosFvgParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)

        if n < max(40, p.swing_length * 2 + 10):
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                stage_code="NO_DATA",
                reason="Yetersiz kapanmış mum verisi",
                checklist=[{"step": "Veri Yeterliliği", "ok": False, "detail": f"{n} mum (<40)"}],
            )

        cache_key = (p.swing_length, False)
        bundle = ctx.smc_cache.get(cache_key)
        if bundle is None:
            bundle = compute_smc_overlays(bars, swing_length=p.swing_length)
            ctx.smc_cache[cache_key] = bundle

        atr_list = bundle["atr"]
        atr_now = float(atr_list[-1]) if atr_list else 0.0
        last_bar = bars[-1]
        live = ctx.live_price if ctx.live_price > 0 else last_bar.close

        all_bos = bundle.get("all_bos_choch") or []
        all_fvgs = bundle.get("all_fvgs") or []
        overlays = bundle.get("overlays") or {}

        # 1. En son onaylı BOS/CHoCH (son bos_lookback_bars içinde)
        recent_bos = [b for b in all_bos if (n - 1 - b["broken_index"]) <= p.bos_lookback_bars]
        if not recent_bos:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=10,
                stage_code="NO_ZONE",
                reason="Son pencerede onaylı BOS/CHoCH yok",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[
                    {"step": "Veri Yeterliliği", "ok": True, "detail": f"{n} mum"},
                    {"step": "Yapı Kırılımı (BOS/CHoCH)", "ok": False, "detail": "Son pencerede kırılım yok"},
                ],
                overlays=overlays,
            )

        latest_bos = recent_bos[-1]
        bias_dir = Direction.BUY if latest_bos["direction"] == "bullish" else Direction.SELL
        bias_str = latest_bos["direction"]

        # 2. Kırılım yönünde taze (dolmamış) ve yeterli genişlikte FVG
        candidate_fvgs = [
            f
            for f in all_fvgs
            if f["direction"] == bias_str
            and not f["mitigated"]
            and (n - 1 - f["index"]) <= p.bos_lookback_bars + 10
            and (atr_now <= 0 or (f["top"] - f["bottom"]) >= p.fvg_min_gap_atr * atr_now)
        ]

        if not candidate_fvgs:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=35,
                stage_code="NO_ZONE",
                reason=f"{latest_bos['label']} var fakat aktif FVG bölgesi yok",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                score_breakdown={"structure": 35},
                checklist=[
                    {"step": "Yapı Kırılımı", "ok": True, "detail": f"{latest_bos['label']} @ {latest_bos['price']:.5g}"},
                    {"step": "Aktif FVG Bölgesi", "ok": False, "detail": "Yön uyumlu taze FVG bulunamadı"},
                ],
                overlays=overlays,
            )

        fvg = candidate_fvgs[-1]
        pad = p.zone_pad_atr * atr_now
        zone_top = float(fvg["top"])
        zone_bottom = float(fvg["bottom"])
        in_zone = (zone_bottom - pad) <= live <= (zone_top + pad)

        checklist = [
            {"step": "Yapı Kırılımı", "ok": True, "detail": f"{latest_bos['label']} @ {latest_bos['price']:.5g}"},
            {"step": "Aktif FVG Bölgesi", "ok": True, "detail": f"{zone_bottom:.5g} – {zone_top:.5g}"},
            {
                "step": "Bölge Retest",
                "ok": in_zone,
                "detail": "Fiyat FVG bölgesinde" if in_zone else f"Fiyat ({live:.5g}) bölgeye çekilmeyi bekliyor",
            },
        ]

        if not in_zone:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=55,
                stage_code="WAIT_ZONE",
                reason=f"{bias_dir.value} yönü hazır, FVG retest bekleniyor ({zone_bottom:.5g}-{zone_top:.5g})",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown={"structure": 35, "fvg_zone": 20},
                checklist=checklist,
                overlays=overlays,
            )

        # 3. Yapısal SL + R bandı
        buf = p.sl_buffer_atr * atr_now
        sl = (zone_bottom - buf) if bias_dir == Direction.BUY else (zone_top + buf)
        risk_dist = abs(live - sl)
        r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
        r_ok = risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr
        checklist.append(
            {
                "step": "Risk / ATR Bandı",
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
                setup=Direction.NONE,
                score=65,
                stage_code="R_BAND",
                reason=f"SL mesafesi ATR bandı dışında ({r_atr:.2f}×ATR)",
                entry_price=live,
                stop_loss=sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown={"structure": 35, "fvg_zone": 20, "retest": 10},
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if bias_dir == Direction.BUY else -1.0
        tp1 = live + sign * risk_dist * ctx.tp_r_multiple
        tp2 = live + sign * risk_dist * max(4.0, ctx.tp_r_multiple * 2.0)
        zkey = f"{ctx.symbol}|{self.id}|{bias_dir.value}|{fvg['start_time']}|{round(zone_top,5)}|{round(zone_bottom,5)}"

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=bias_dir,
            score=85,
            stage_code="READY",
            reason=f"{latest_bos['label']} sonrası taze FVG retest ({bias_dir.value})",
            entry_price=live,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=zone_top,
            zone_bottom=zone_bottom,
            score_breakdown={"structure": 35, "fvg_zone": 20, "retest": 15, "r_band": 15},
            checklist=checklist,
            overlays=overlays,
        )

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        """Yalnızca BOS/CHoCH + FVG (+ opsiyonel Swings); OB ve Likidite çizilmez."""
        p: BosFvgParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        out = empty_overlays(self.id)
        bars = ctx.bars
        n = len(bars)

        if n >= max(40, p.swing_length * 2 + 10):
            cache_key = (p.swing_length, False)
            bundle = ctx.smc_cache.get(cache_key)
            if bundle is None:
                bundle = compute_smc_overlays(bars, swing_length=p.swing_length)
                ctx.smc_cache[cache_key] = bundle

            atr_list = bundle["atr"]
            atr_now = float(atr_list[-1]) if atr_list else 0.0
            all_bos = bundle.get("all_bos_choch") or []
            all_fvgs = bundle.get("all_fvgs") or []
            raw_ov = bundle.get("overlays") or {}

            recent_bos = [b for b in all_bos if (n - 1 - b["broken_index"]) <= p.bos_lookback_bars]
            latest_bos = recent_bos[-1] if recent_bos else None

            bos_items: list[dict[str, Any]] = []
            for b in all_bos[-4:]:
                is_primary = latest_bos is not None and b is latest_bos
                bos_items.append(
                    tag_overlay_item(
                        b,
                        role="primary" if is_primary else "context",
                        line_style="solid" if is_primary else "dashed",
                        line_width=1.8 if is_primary else 1.0,
                    )
                )
            out["bos_choch"] = bos_items

            target_fvg = None
            fresh_fvgs = [
                f
                for f in all_fvgs
                if not f["mitigated"]
                and (n - 1 - f["index"]) <= p.bos_lookback_bars + 20
                and (atr_now <= 0 or (f["top"] - f["bottom"]) >= p.fvg_min_gap_atr * atr_now)
            ]
            if latest_bos is not None:
                bias_str = latest_bos["direction"]
                aligned = [
                    f
                    for f in fresh_fvgs
                    if f["direction"] == bias_str and (n - 1 - f["index"]) <= p.bos_lookback_bars + 10
                ]
                if aligned:
                    target_fvg = aligned[-1]

            fvg_items: list[dict[str, Any]] = []
            selected_pool = fresh_fvgs[-4:]
            if target_fvg is not None and target_fvg not in selected_pool:
                selected_pool.append(target_fvg)
            for f in selected_pool:
                is_primary = target_fvg is not None and f is target_fvg
                fvg_items.append(
                    tag_overlay_item(
                        f,
                        role="primary" if is_primary else "context",
                        label=f"{f['label']} (Hedef)" if is_primary else f["label"],
                        line_style="solid" if is_primary else "dashed",
                        line_width=1.6 if is_primary else 1.0,
                    )
                )
            out["fvgs"] = fvg_items
            out["swings"] = list(raw_ov.get("swings") or [])[-24:]
            out["suppress_setup_zone_box"] = target_fvg is not None

        out["layers_meta"] = [
            make_layer_meta("bos", "BOS/CHoCH", default_visible=True, color="emerald", count=len(out["bos_choch"])),
            make_layer_meta("fvg", "Aktif FVG", default_visible=True, color="purple", count=len(out["fvgs"])),
            make_layer_meta("swings", f"Swing ({p.swing_length})", default_visible=False, color="rose", count=len(out["swings"])),
        ]
        return out
