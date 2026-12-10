"""Strateji 3: Sweep + CHoCH Reversal (Sinyalci Mumcu Blueprint §6 saf çekirdek).

Tamamen nedensel (sıfır look-ahead) kronolojik algoritma:
1. Swing onay gecikmesi: swing_k mum kapandıktan sonra swing görünür (confirmed_idx = i + k).
2. Likidite süpürmesi (sweep): fitil swing'i geçer, kapanış içeride kalır.
3. CHoCH: sweep'ten sonraki <= choch_window_bars içinde karşı swing'in gövdeyle kırılması.
4. Bacak FVG: sweep -> CHoCH bacağında ATR filtreli boşluk.
5. Yapısal SL = sweep ekstremi ∓ sl_buffer_atr * ATR; R bandı doğrulaması.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.backend.common.types import Direction, OHLCVBar, StrategyDecision
from app.backend.engine.smc_causal import calculate_atr
from app.backend.strategies.base import (
    BaseStrategy,
    StrategyContext,
    empty_overlays,
    make_layer_meta,
)


class SweepChochParams(BaseModel):
    swing_k: int = Field(default=2, ge=1, le=10, title="Swing K", description="Swing onayı için sol/sağ mum sayısı")
    sweep_lookback_bars: int = Field(default=36, ge=10, le=120, title="Sweep Bakış Penceresi")
    choch_window_bars: int = Field(default=8, ge=2, le=30, title="CHoCH Penceresi (Mum)")
    max_setup_age_bars: int = Field(default=12, ge=2, le=48, title="Max Kurulum Yaşı (Mum)")
    fvg_min_gap_atr: float = Field(default=0.3, ge=0.05, le=2.0, title="Min Bacak FVG (ATR)")
    sl_buffer_atr: float = Field(default=0.25, ge=0.05, le=2.0, title="SL Tamponu (ATR)")
    r_min_atr: float = Field(default=1.0, ge=0.2, le=5.0, title="Min Risk (ATR)")
    r_max_atr: float = Field(default=4.5, ge=1.0, le=12.0, title="Max Risk (ATR)")
    entry_mode: Literal["confirm", "retest"] = Field(default="confirm", title="Giriş Modu", description="confirm: CHoCH kapanışında; retest: bacak FVG içinde")


@dataclass
class _Swing:
    idx: int
    confirmed_idx: int
    kind: Literal["H", "L"]
    price: float


@dataclass
class _Sweep:
    idx: int
    sw_idx: int
    direction: Direction  # BULL -> BUY, BEAR -> SELL
    swept_price: float


def _detect_swings(bars: list[OHLCVBar], k: int) -> list[_Swing]:
    n = len(bars)
    out: list[_Swing] = []
    for i in range(k, n - k):
        hi = bars[i].high
        lo = bars[i].low
        is_h = all(hi > bars[i - j].high and hi >= bars[i + j].high for j in range(1, k + 1))
        is_l = all(lo < bars[i - j].low and lo <= bars[i + j].low for j in range(1, k + 1))
        if is_h:
            out.append(_Swing(idx=i, confirmed_idx=i + k, kind="H", price=hi))
        if is_l:
            out.append(_Swing(idx=i, confirmed_idx=i + k, kind="L", price=lo))
    return out


def _detect_sweeps(bars: list[OHLCVBar], swings: list[_Swing], lookback: int) -> list[_Sweep]:
    n = len(bars)
    by_confirm: dict[int, list[_Swing]] = {}
    for s in swings:
        by_confirm.setdefault(s.confirmed_idx, []).append(s)

    intact_h: list[_Swing] = []
    intact_l: list[_Swing] = []
    sweeps: list[_Sweep] = []

    for i in range(n):
        for s in by_confirm.get(i, []):
            if s.kind == "H":
                intact_h.append(s)
            else:
                intact_l.append(s)

        b = bars[i]
        # High tarafı
        next_h: list[_Swing] = []
        for sh in intact_h:
            age = i - sh.idx
            if age > lookback:
                continue
            if b.close > sh.price:
                continue  # Gövdeyle kırıldı, sweep değil
            if b.high > sh.price and b.close < sh.price:
                sweeps.append(_Sweep(idx=i, sw_idx=sh.idx, direction=Direction.SELL, swept_price=sh.price))
                continue
            next_h.append(sh)
        intact_h = next_h

        # Low tarafı
        next_l: list[_Swing] = []
        for sl_sw in intact_l:
            age = i - sl_sw.idx
            if age > lookback:
                continue
            if b.close < sl_sw.price:
                continue
            if b.low < sl_sw.price and b.close > sl_sw.price:
                sweeps.append(_Sweep(idx=i, sw_idx=sl_sw.idx, direction=Direction.BUY, swept_price=sl_sw.price))
                continue
            next_l.append(sl_sw)
        intact_l = next_l

    return sweeps


class SweepChochReversalStrategy(BaseStrategy):
    id = "sweep_choch_reversal"
    name = "Sweep + CHoCH Reversal"
    description = "Sıfır look-ahead likidite süpürmesi (Sweep), karakter değişimi (CHoCH), bacak FVG ve yapısal ATR SL dönüş stratejisi."
    category = "SMC Dönüş"
    recommended_timeframe = "1h"
    recommended_timeframes = ["1h", "4h"]
    required_indicators = ["swings", "liquidity_sweep", "choch", "fvg"]
    params_model = SweepChochParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: SweepChochParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)

        if n < 40:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                stage_code="NO_DATA",
                reason=f"En az 40 kapanmış mum gerekli (mevcut {n})",
                checklist=[{"step": "Veri Yeterliliği", "ok": False, "detail": f"{n}/40 mum"}],
            )

        atr_list = calculate_atr(bars, period=14)
        atr_now = atr_list[-1] if atr_list else 0.0
        last_bar = bars[-1]
        live = ctx.live_price if ctx.live_price > 0 else last_bar.close

        swings = _detect_swings(bars, p.swing_k)
        sweeps = _detect_sweeps(bars, swings, p.sweep_lookback_bars)

        found_setup = None
        for swp in reversed(sweeps):
            if (n - 1 - swp.idx) > p.max_setup_age_bars:
                break

            opp_kind = "H" if swp.direction == Direction.BUY else "L"
            # Sweep öncesi karşı swing'ler
            cand_swings = [s for s in swings if s.kind == opp_kind and swp.sw_idx < s.idx < swp.idx]
            if not cand_swings:
                continue

            choch_idx: int | None = None
            choch_level: float | None = None
            choch_ref_idx: int | None = None
            end_search = min(n - 1, swp.idx + p.choch_window_bars)
            for b_idx in range(swp.idx + 1, end_search + 1):
                for s in reversed(cand_swings):
                    if s.confirmed_idx >= b_idx:
                        continue
                    # Daha önce gövdeyle kırılmamış olmalı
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
                        choch_ref_idx = s.idx
                        break
                if choch_idx is not None:
                    break

            if choch_idx is None or choch_level is None or choch_ref_idx is None:
                continue

            # Sweep -> CHoCH arası ekstrem kontrolü (sonrasında gövdeyle geçilmemiş olmalı)
            if swp.direction == Direction.BUY:
                sweep_ext = min(bars[m].low for m in range(swp.idx, choch_idx + 1))
                invalidated = any(bars[m].close < sweep_ext for m in range(choch_idx + 1, n))
            else:
                sweep_ext = max(bars[m].high for m in range(swp.idx, choch_idx + 1))
                invalidated = any(bars[m].close > sweep_ext for m in range(choch_idx + 1, n))
            if invalidated:
                continue

            # Bacak FVG (opsiyonel ama retest modu ve bölge anahtarı için arıyoruz)
            leg_fvg: tuple[int, float, float] | None = None
            for k in range(choch_idx, max(swp.idx + 1, 1), -1):
                if k - 2 < 0:
                    break
                if swp.direction == Direction.BUY:
                    gap = bars[k].low - bars[k - 2].high
                    if gap > 0 and bars[k - 1].close > bars[k - 2].high and (atr_now <= 0 or gap >= p.fvg_min_gap_atr * atr_now):
                        leg_fvg = (k - 2, bars[k].low, bars[k - 2].high)
                        break
                else:
                    gap = bars[k - 2].low - bars[k].high
                    if gap > 0 and bars[k - 1].close < bars[k - 2].low and (atr_now <= 0 or gap >= p.fvg_min_gap_atr * atr_now):
                        leg_fvg = (k - 2, bars[k - 2].low, bars[k].high)
                        break

            found_setup = (swp, choch_idx, choch_level, choch_ref_idx, sweep_ext, leg_fvg)
            break

        overlays = self._compose_overlays(bars, p, swings, sweeps, found_setup)

        if found_setup is None:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=0,
                stage_code="NO_ZONE",
                reason="Aktif Sweep + CHoCH dönüş kurulumu yok",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                checklist=[
                    {"step": "Likidite Süpürmesi (Sweep)", "ok": len(sweeps) > 0, "detail": f"Son {len(sweeps)} sweep"},
                    {"step": "CHoCH Kırılımı", "ok": False, "detail": "Geçerli Sweep+CHoCH eşleşmesi yok"},
                ],
                overlays=overlays,
            )

        swp, choch_idx, choch_level, _choch_ref_idx, sweep_ext, leg_fvg = found_setup
        zone_top = leg_fvg[1] if leg_fvg else max(choch_level, sweep_ext)
        zone_bottom = leg_fvg[2] if leg_fvg else min(choch_level, sweep_ext)

        # Giriş modu teyidi
        if p.entry_mode == "confirm":
            confirm_ok = choch_idx == n - 1
            confirm_detail = "CHoCH son kapanmış mumda onaylandı" if confirm_ok else f"CHoCH {n - 1 - choch_idx} mum önce gerçekleşti"
        else:
            if leg_fvg is None:
                confirm_ok = False
                confirm_detail = "Retest için bacak FVG oluşmadı"
            else:
                confirm_ok = zone_bottom <= live <= zone_top
                confirm_detail = "Fiyat bacak FVG içinde" if confirm_ok else f"Fiyat ({live:.5g}) FVG retesti bekliyor"

        checklist = [
            {"step": "Likidite Süpürmesi", "ok": True, "detail": f"{swp.direction.value} sweep @ {swp.swept_price:.5g}"},
            {"step": "CHoCH Kırılımı", "ok": True, "detail": f"CHoCH @ {choch_level:.5g}"},
            {"step": f"Giriş Teyidi ({p.entry_mode})", "ok": confirm_ok, "detail": confirm_detail},
        ]

        if not confirm_ok:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=40,
                stage_code="WAIT_ZONE",
                reason=f"Sweep+CHoCH hazır; {confirm_detail}",
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown={"sweep_choch": 40},
                checklist=checklist,
                overlays=overlays,
            )

        sl = (
            sweep_ext - p.sl_buffer_atr * atr_now
            if swp.direction == Direction.BUY
            else sweep_ext + p.sl_buffer_atr * atr_now
        )
        risk_dist = abs(live - sl)
        r_atr = (risk_dist / atr_now) if atr_now > 0 else 1.5
        r_ok = risk_dist > 0 and p.r_min_atr <= r_atr <= p.r_max_atr
        checklist.append(
            {
                "step": "Yapısal R Bandı",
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
                reason=f"Yapısal SL mesafesi ATR bandı dışında ({r_atr:.2f}×ATR)",
                entry_price=live,
                stop_loss=sl,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=zone_top,
                zone_bottom=zone_bottom,
                score_breakdown={"sweep_choch": 40, "confirm": 20},
                checklist=checklist,
                overlays=overlays,
            )

        sign = 1.0 if swp.direction == Direction.BUY else -1.0
        tp1 = live + sign * risk_dist * ctx.tp_r_multiple
        tp2 = live + sign * risk_dist * max(4.0, ctx.tp_r_multiple * 2.0)
        swp_ts = int(bars[swp.idx].timestamp.timestamp())
        zkey = f"{ctx.symbol}|{self.id}|{swp.direction.value}|{swp_ts}|{round(zone_top,5)}|{round(zone_bottom,5)}"

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=swp.direction,
            score=85,
            stage_code="READY",
            reason=f"Sweep + CHoCH {swp.direction.value} kurulumu hazır",
            entry_price=live,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=zone_top,
            zone_bottom=zone_bottom,
            score_breakdown={"sweep_choch": 40, "confirm": 20, "r_band": 25},
            checklist=checklist,
            overlays=overlays,
        )

    def _compose_overlays(
        self,
        bars: list[OHLCVBar],
        p: SweepChochParams,
        swings: list[_Swing],
        sweeps: list[_Sweep],
        found_setup: tuple[_Sweep, int, float, int, float, tuple[int, float, float] | None] | None,
    ) -> dict[str, Any]:
        out = empty_overlays(self.id)
        if not bars:
            return out
        last_t = int(bars[-1].timestamp.timestamp())
        out["swings"] = [
            {
                "time": int(bars[s.idx].timestamp.timestamp()),
                "price": round(float(s.price), 6),
                "direction": "high" if s.kind == "H" else "low",
                "label": "SH" if s.kind == "H" else "SL",
            }
            for s in swings[-24:]
        ]

        if found_setup is not None:
            swp, choch_idx, choch_level, choch_ref_idx, _sweep_ext, leg_fvg = found_setup
            dir_str = "bullish" if swp.direction == Direction.BUY else "bearish"
            sw_t = int(bars[swp.sw_idx].timestamp.timestamp())
            swp_t = int(bars[swp.idx].timestamp.timestamp())
            choch_ref_t = int(bars[choch_ref_idx].timestamp.timestamp())
            choch_t = int(bars[choch_idx].timestamp.timestamp())

            out["liquidity"].append(
                {
                    "kind": "liquidity",
                    "direction": dir_str,
                    "start_time": sw_t,
                    "end_time": swp_t,
                    "price": round(float(swp.swept_price), 6),
                    "swept": True,
                    "label": "SSL Sweep" if swp.direction == Direction.BUY else "BSL Sweep",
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
                    "price": round(float(choch_level), 6),
                    "label": "CHoCH+" if swp.direction == Direction.BUY else "CHoCH-",
                    "role": "primary",
                    "color": "#60a5fa",
                    "line_style": "solid",
                    "line_width": 1.8,
                }
            )
            out["markers"].append(
                {
                    "time": swp_t,
                    "position": "belowBar" if swp.direction == Direction.BUY else "aboveBar",
                    "shape": "arrowUp" if swp.direction == Direction.BUY else "arrowDown",
                    "color": "#22c55e" if swp.direction == Direction.BUY else "#ef4444",
                    "text": "SWEEP",
                }
            )
            if leg_fvg is not None:
                f_idx, f_top, f_bot = leg_fvg
                out["fvgs"].append(
                    {
                        "kind": "fvg",
                        "direction": dir_str,
                        "start_time": int(bars[f_idx].timestamp.timestamp()),
                        "end_time": last_t,
                        "top": round(float(f_top), 6),
                        "bottom": round(float(f_bot), 6),
                        "mitigated": False,
                        "label": "Bacak FVG",
                        "role": "primary",
                        "fill_color": "rgba(168, 85, 247, 0.22)" if swp.direction == Direction.BUY else "rgba(217, 70, 239, 0.22)",
                        "border_color": "rgba(192, 132, 252, 0.95)" if swp.direction == Direction.BUY else "rgba(232, 121, 249, 0.95)",
                        "line_style": "solid",
                        "line_width": 1.6,
                    }
                )
                out["suppress_setup_zone_box"] = True
        else:
            for swp in sweeps[-3:]:
                dir_str = "bullish" if swp.direction == Direction.BUY else "bearish"
                sw_t = int(bars[swp.sw_idx].timestamp.timestamp())
                swp_t = int(bars[swp.idx].timestamp.timestamp())
                out["liquidity"].append(
                    {
                        "kind": "liquidity",
                        "direction": dir_str,
                        "start_time": sw_t,
                        "end_time": swp_t,
                        "price": round(float(swp.swept_price), 6),
                        "swept": True,
                        "label": "SSL Sweep" if swp.direction == Direction.BUY else "BSL Sweep",
                        "role": "context",
                        "color": "rgba(250, 204, 21, 0.55)",
                        "line_style": "dashed",
                        "line_width": 1.0,
                    }
                )
                out["markers"].append(
                    {
                        "time": swp_t,
                        "position": "belowBar" if swp.direction == Direction.BUY else "aboveBar",
                        "shape": "arrowUp" if swp.direction == Direction.BUY else "arrowDown",
                        "color": "rgba(34, 197, 94, 0.65)" if swp.direction == Direction.BUY else "rgba(239, 68, 68, 0.65)",
                        "text": "SWP",
                    }
                )

        out["layers_meta"] = [
            make_layer_meta("liquidity", "Sweep", default_visible=True, color="amber", count=len(out["liquidity"])),
            make_layer_meta("bos", "CHoCH", default_visible=True, color="blue", count=len(out["bos_choch"])),
            make_layer_meta("fvg", "Bacak FVG", default_visible=True, color="purple", count=len(out["fvgs"])),
            make_layer_meta("markers", "SWEEP Oku", default_visible=True, color="emerald", count=len(out["markers"])),
            make_layer_meta("swings", f"Swing k={p.swing_k}", default_visible=False, color="rose", count=len(out["swings"])),
        ]
        return out

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        if isinstance(decision.overlays, dict) and decision.overlays.get("layers_meta"):
            return dict(decision.overlays)
        p: SweepChochParams = self.parse_params(ctx.params)  # type: ignore[assignment]
        if len(ctx.bars) < 40:
            out = empty_overlays(self.id)
            out["layers_meta"] = [
                make_layer_meta("liquidity", "Sweep", default_visible=True, color="amber", count=0),
                make_layer_meta("bos", "CHoCH", default_visible=True, color="blue", count=0),
                make_layer_meta("fvg", "Bacak FVG", default_visible=True, color="purple", count=0),
                make_layer_meta("markers", "SWEEP Oku", default_visible=True, color="emerald", count=0),
                make_layer_meta("swings", f"Swing k={p.swing_k}", default_visible=False, color="rose", count=0),
            ]
            return out
        dec = self.evaluate(ctx)
        return dict(dec.overlays) if isinstance(dec.overlays, dict) else empty_overlays(self.id)
