"""Strateji 2: Order Block + Liquidity Sweep.

Akış (sıfır look-ahead):
1. Kapanmış mumlarda taze (mitigated olmayan) Order Block bölgelerini tespit et.
2. Yakın geçmişte likidite süpürmesi veya destekleyici likidite bölgesi olup olmadığını puanla.
3. Fiyat taze OB bölgesine dokunduğunda yapısal SL + R:R TP üret.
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


class ObLiquidityParams(BaseModel):
    swing_length: int = Field(default=5, ge=2, le=30, title="Swing Uzunluğu")
    ob_max_age_bars: int = Field(default=60, ge=10, le=200, title="Max OB Yaşı (Mum)")
    zone_pad_atr: float = Field(default=0.2, ge=0.0, le=1.5, title="OB Temas Toleransı (ATR)")
    sl_buffer_atr: float = Field(default=0.3, ge=0.05, le=2.0, title="SL Tamponu (ATR)")
    require_liquidity: bool = Field(default=False, title="Likidite Şartı", description="True ise son pencerede likidite/süpürme olmadan giriş açmaz")
    r_min_atr: float = Field(default=0.5, ge=0.1, le=5.0, title="Min Risk (ATR)")
    r_max_atr: float = Field(default=4.5, ge=1.0, le=12.0, title="Max Risk (ATR)")


class ObLiquidityStrategy(BaseStrategy):
    id = "ob_liquidity_sweep"
    name = "Order Block + Liquidity"
    description = "Kurumsal Order Block (OB) bölgesine geri dönüş ve likidite süpürmesi teyitli SMC tepki stratejisi."
    category = "SMC Likidite"
    recommended_timeframe = "15m"
    recommended_timeframes = ["15m", "1h"]
    required_indicators = ["swing_highs_lows", "ob", "liquidity"]
    params_model = ObLiquidityParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: ObLiquidityParams = self.parse_params(ctx.params)  # type: ignore[assignment]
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

        all_obs = bundle.get("all_obs") or []
        all_liq = bundle.get("all_liquidity") or []
        overlays = bundle.get("overlays") or {}

        active_obs = [
            ob
            for ob in all_obs
            if not ob["mitigated"] and (n - 1 - ob["index"]) <= p.ob_max_age_bars
        ]

        if not active_obs:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=10,
                stage_code="NO_ZONE",
                reason="Aktif taze Order Block bulunamadı",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[{"step": "Taze Order Block", "ok": False, "detail": "Son pencerede aktif OB yok"}],
                overlays=overlays,
            )

        pad = p.zone_pad_atr * atr_now
        # Fiyata en yakın veya temas eden OB'yi seç
        touched_obs = [
            ob for ob in active_obs if (ob["bottom"] - pad) <= live <= (ob["top"] + pad)
        ]
        selected_ob = touched_obs[-1] if touched_obs else active_obs[-1]
        in_zone = len(touched_obs) > 0

        bias_dir = Direction.BUY if selected_ob["direction"] == "bullish" else Direction.SELL
        zone_top = float(selected_ob["top"])
        zone_bottom = float(selected_ob["bottom"])

        # Yakın pencerede likidite/süpürme kontrolü
        recent_liq = [
            lq
            for lq in all_liq
            if (n - 1 - (lq["swept_index"] or lq["end_index"])) <= p.ob_max_age_bars
        ]
        has_swept = any(lq["swept"] for lq in recent_liq)
        liq_bonus = 20 if has_swept else (10 if recent_liq else 0)

        checklist = [
            {"step": "Taze Order Block", "ok": True, "detail": f"{selected_ob['label']} ({zone_bottom:.5g}–{zone_top:.5g})"},
            {
                "step": "Likidite / Sweep Teyidi",
                "ok": bool(recent_liq),
                "detail": "Likidite süpürüldü" if has_swept else ("Likidite havuzu mevcut" if recent_liq else "Yakın likidite yok"),
            },
            {
                "step": "OB Bölgesi Teması",
                "ok": in_zone,
                "detail": "Fiyat OB bölgesinde" if in_zone else f"Fiyat ({live:.5g}) OB teması bekliyor",
            },
        ]

        if p.require_liquidity and not recent_liq:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=35,
                stage_code="NO_ZONE",
                reason="Likidite teyidi şartı sağlanmadı",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown={"order_block": 35},
                checklist=checklist,
                overlays=overlays,
            )

        if not in_zone:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=40 + liq_bonus,
                stage_code="WAIT_ZONE",
                reason=f"{selected_ob['label']} hazır, fiyatın bölgeye dönüşü bekleniyor",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown={"order_block": 40, "liquidity": liq_bonus},
                checklist=checklist,
                overlays=overlays,
            )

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
                score=60,
                stage_code="R_BAND",
                reason=f"OB SL mesafesi ATR bandı dışında ({r_atr:.2f}×ATR)",
                entry_price=live,
                stop_loss=sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if bias_dir == Direction.BUY else -1.0
        tp1 = live + sign * risk_dist * ctx.tp_r_multiple
        tp2 = live + sign * risk_dist * max(4.0, ctx.tp_r_multiple * 2.0)
        zkey = f"{ctx.symbol}|{self.id}|{bias_dir.value}|{selected_ob['start_time']}|{round(zone_top,5)}|{round(zone_bottom,5)}"
        total_score = min(95, 70 + liq_bonus)

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=bias_dir,
            score=total_score,
            stage_code="READY",
            reason=f"{selected_ob['label']} teması + {'Sweep teyitli' if has_swept else 'OB tepkisi'}",
            entry_price=live,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=zone_top,
            zone_bottom=zone_bottom,
            score_breakdown={"order_block": 40, "touch": 15, "r_band": 15, "liquidity": liq_bonus},
            checklist=checklist,
            overlays=overlays,
        )

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        """Yalnızca Taze Order Block + Likidite/Sweep (+ opsiyonel Swings); FVG ve BOS çizilmez."""
        p: ObLiquidityParams = self.parse_params(ctx.params)  # type: ignore[assignment]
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
            live = ctx.live_price if ctx.live_price > 0 else bars[-1].close
            all_obs = bundle.get("all_obs") or []
            all_liq = bundle.get("all_liquidity") or []
            raw_ov = bundle.get("overlays") or {}

            active_obs = [
                ob
                for ob in all_obs
                if not ob["mitigated"] and (n - 1 - ob["index"]) <= p.ob_max_age_bars
            ]
            pad = p.zone_pad_atr * atr_now
            touched_obs = [
                ob for ob in active_obs if (ob["bottom"] - pad) <= live <= (ob["top"] + pad)
            ]
            selected_ob = touched_obs[-1] if touched_obs else (active_obs[-1] if active_obs else None)

            ob_pool = active_obs[-4:]
            if selected_ob is not None and selected_ob not in ob_pool:
                ob_pool.append(selected_ob)
            out["obs"] = [
                tag_overlay_item(
                    ob,
                    role="primary" if (selected_ob is not None and ob is selected_ob) else "context",
                    label=f"{ob['label']} (Hedef)" if (selected_ob is not None and ob is selected_ob) else ob["label"],
                    line_style="solid" if (selected_ob is not None and ob is selected_ob) else "dashed",
                    line_width=1.6 if (selected_ob is not None and ob is selected_ob) else 1.0,
                )
                for ob in ob_pool
            ]

            recent_liq = [
                lq
                for lq in all_liq
                if (n - 1 - (lq["swept_index"] or lq["end_index"])) <= p.ob_max_age_bars
            ][-5:]
            out["liquidity"] = [
                tag_overlay_item(
                    lq,
                    role="primary" if (lq.get("swept") or idx == len(recent_liq) - 1) else "context",
                    line_width=1.5 if lq.get("swept") else 1.0,
                )
                for idx, lq in enumerate(recent_liq)
            ]
            out["swings"] = list(raw_ov.get("swings") or [])[-24:]
            out["suppress_setup_zone_box"] = selected_ob is not None

        out["layers_meta"] = [
            make_layer_meta("ob", "Taze OB", default_visible=True, color="cyan", count=len(out["obs"])),
            make_layer_meta("liquidity", "Likidite / Sweep", default_visible=True, color="amber", count=len(out["liquidity"])),
            make_layer_meta("swings", f"Swing ({p.swing_length})", default_visible=False, color="rose", count=len(out["swings"])),
        ]
        return out
