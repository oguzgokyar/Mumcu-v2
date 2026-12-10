"""Strateji 4: Larry Connors RSI(2) + 200MA (Dip Alımı / Ortalamaya Dönüş).

Sıfır look-ahead kuralları (yalnızca kapanmış mumlar):
1. Trend Filtresi: Kapanış > SMA(200) (ana yükseliş trendi).
2. Aşırı Satım Tetikleyicisi: Wilder RSI(2) < rsi_buy_threshold (klasik 10; derin dip < 5).
3. Modern Risk Koruması: Yapısal kuyruk riski koruması için SL = giriş - sl_atr_mult * ATR(14).
4. Çıkış / Hedef: Orijinal Connors kuralı fiyat kapanışla SMA(5) üzerine sıçradığında (SMA5_EXIT)
   veya TP1/R:R hedefine ulaştığında kapanır.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from app.backend.common.types import Direction, OHLCVBar, StrategyDecision
from app.backend.engine.smc_causal import calculate_atr
from app.backend.strategies.base import (
    BaseStrategy,
    StrategyContext,
    empty_overlays,
    make_layer_meta,
)


class Rsi2Ma200Params(BaseModel):
    ma_trend_period: int = Field(
        default=200,
        ge=50,
        le=400,
        title="Ana Trend MA",
        description="Uzun vadeli trend filtresi (klasik 200 SMA)",
    )
    ma_exit_period: int = Field(
        default=5,
        ge=2,
        le=30,
        title="Çıkış / Hedef MA",
        description="Ortalamaya dönüş çıkış hareketli ortalaması (klasik 5 SMA)",
    )
    rsi_period: int = Field(
        default=2,
        ge=2,
        le=14,
        title="RSI Periyodu",
        description="Kısa vadeli aşırı satım göstergesi (klasik 2)",
    )
    rsi_buy_threshold: float = Field(
        default=10.0,
        ge=1.0,
        le=35.0,
        title="Alım RSI Eşiği",
        description="RSI(2) bu değerin altına düştüğünde dip alımı tetiklenir (klasik 10, seçici 5)",
    )
    allow_short: bool = Field(
        default=False,
        title="Tepe Satışı (Short)",
        description="Açılırsa fiyat < 200MA ve RSI(2) > Satım Eşiği olduğunda short üretir",
    )
    rsi_sell_threshold: float = Field(
        default=90.0,
        ge=65.0,
        le=99.0,
        title="Satım RSI Eşiği",
        description="allow_short açıkken tepe satışı RSI eşiği (klasik 90)",
    )
    sl_atr_mult: float = Field(
        default=2.5,
        ge=0.5,
        le=8.0,
        title="Stop Loss (ATR)",
        description="Kuyruk riski koruması için ATR tabanlı stop mesafesi",
    )
    use_sma5_exit: bool = Field(
        default=False,
        title="5MA Dinamik Çıkış",
        description="Açılırsa 2R TP yerine kapanış 5MA üzerine sıçradığında erken çıkış yapar (orijinal Connors)",
    )
    max_hold_bars: int = Field(
        default=0,
        ge=0,
        le=500,
        title="Max Tutma (0=Kapalı)",
        description="0 ise zaman stopu kapalıdır (saf SL/TP); >0 ise belirtilen mum sonunda pozisyon kapanır",
    )


def compute_sma_array(closes: np.ndarray, period: int) -> np.ndarray:
    """Saf nedensel (causal) basit hareketli ortalama."""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period or period <= 0:
        return out
    csum = np.cumsum(np.insert(closes, 0, 0.0))
    out[period - 1 :] = (csum[period:] - csum[:-period]) / float(period)
    return out


def compute_wilder_rsi_array(closes: np.ndarray, period: int = 2) -> np.ndarray:
    """Saf nedensel Wilder RSI dizisi (sıfır look-ahead)."""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= period:
        return out
    deltas = np.diff(closes)
    gains = np.where(deltas > 0.0, deltas, 0.0)
    losses = np.where(deltas < 0.0, -deltas, 0.0)

    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))
    if avg_loss == 0.0:
        out[period] = 100.0 if avg_gain > 0.0 else 50.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100.0 - (100.0 / (1.0 + rs))

    for i in range(period + 1, n):
        g = float(gains[i - 1])
        l = float(losses[i - 1])
        avg_gain = ((avg_gain * (period - 1)) + g) / period
        avg_loss = ((avg_loss * (period - 1)) + l) / period
        if avg_loss == 0.0:
            out[i] = 100.0 if avg_gain > 0.0 else 50.0
        else:
            rs = avg_gain / avg_loss
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def build_ma_overlay_lines(
    bars: list[OHLCVBar],
    trend_period: int = 200,
    exit_period: int = 5,
) -> list[dict[str, object]]:
    """Grafik üzerinde 200MA ve 5MA çizgilerini göstermek için seri verisi üretir."""
    if len(bars) < exit_period + 2:
        return []
    closes = np.array([b.close for b in bars], dtype=np.float64)
    times = [int(b.timestamp.timestamp()) for b in bars]
    sma_trend = compute_sma_array(closes, trend_period)
    sma_exit = compute_sma_array(closes, exit_period)

    lines: list[dict[str, object]] = []
    trend_pts = [
        {"time": times[i], "value": float(sma_trend[i])}
        for i in range(len(bars))
        if not np.isnan(sma_trend[i])
    ]
    if trend_pts:
        lines.append(
            {
                "id": f"sma_{trend_period}",
                "label": f"{trend_period}MA",
                "color": "#f59e0b",
                "lineWidth": 2,
                "points": trend_pts,
            }
        )

    exit_pts = [
        {"time": times[i], "value": float(sma_exit[i])}
        for i in range(len(bars))
        if not np.isnan(sma_exit[i])
    ]
    if exit_pts:
        lines.append(
            {
                "id": f"sma_{exit_period}",
                "label": f"{exit_period}MA (Çıkış)",
                "color": "#38bdf8",
                "lineWidth": 1,
                "points": exit_pts,
            }
        )
    return lines


class Rsi2Ma200DipStrategy(BaseStrategy):
    id = "rsi2_ma200_dip"
    name = "RSI(2) + 200MA (Dip Alımı)"
    description = (
        "Larry Connors ortalamaya dönüş stratejisi: Fiyat 200 SMA üzerindeyken RSI(2) aşırı satım "
        "bölgesine (<10) düştüğünde dip alımı yapar, 5 SMA üzerinde kâr alır (ATR stop korumalı)."
    )
    category = "Mean Reversion"
    recommended_timeframe = "1d"
    recommended_timeframes = ["1d", "4h", "1h"]
    required_indicators = ["sma_200", "sma_5", "rsi_2", "atr_14"]
    params_model = Rsi2Ma200Params

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p: Rsi2Ma200Params = self.parse_params(ctx.params)  # type: ignore[assignment]
        bars = ctx.bars
        n = len(bars)
        min_needed = p.ma_trend_period + 2

        if n < min_needed:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                stage_code="NO_DATA",
                reason=f"200MA için en az {min_needed} kapanmış mum gerekli (mevcut {n})",
                checklist=[
                    {"step": f"Veri Yeterliliği (≥{min_needed} mum)", "ok": False, "detail": f"{n} mum mevcut"}
                ],
            )

        closes = np.array([b.close for b in bars], dtype=np.float64)
        sma_trend = compute_sma_array(closes, p.ma_trend_period)
        sma_exit = compute_sma_array(closes, p.ma_exit_period)
        rsi_arr = compute_wilder_rsi_array(closes, p.rsi_period)
        atr_list = calculate_atr(bars, period=14)

        last_bar = bars[-1]
        close_now = float(closes[-1])
        live = ctx.live_price if ctx.live_price > 0 else close_now
        ma200 = float(sma_trend[-1])
        ma5 = float(sma_exit[-1])
        rsi2 = float(rsi_arr[-1])
        atr_now = float(atr_list[-1]) if atr_list else 0.0

        above_200 = close_now > ma200
        below_200 = close_now < ma200
        dist_200_pct = ((close_now - ma200) / ma200 * 100.0) if ma200 > 0 else 0.0

        # Long (Dip Alımı) değerlendirmesi
        is_long_dip = above_200 and rsi2 <= p.rsi_buy_threshold
        is_short_rip = p.allow_short and below_200 and rsi2 >= p.rsi_sell_threshold

        # Yaklaşan dip (WAIT_ZONE) tespiti
        approaching_long = above_200 and rsi2 <= min(30.0, p.rsi_buy_threshold * 2.5)
        approaching_short = p.allow_short and below_200 and rsi2 >= max(70.0, 100.0 - (100.0 - p.rsi_sell_threshold) * 2.5)

        checklist = [
            {
                "step": f"Ana Trend ({p.ma_trend_period}MA)",
                "ok": above_200 or (p.allow_short and below_200),
                "detail": f"Fiyat {p.ma_trend_period}MA ({ma200:.5g}) {'üzerinde' if above_200 else 'altında'} ({dist_200_pct:+.2f}%)",
            },
            {
                "step": f"RSI({p.rsi_period}) Dip Tetikleyicisi",
                "ok": is_long_dip or is_short_rip,
                "detail": f"RSI({p.rsi_period}) = {rsi2:.1f} (Alım ≤ {p.rsi_buy_threshold:g})",
            },
            {
                "step": f"Hedef ({p.ma_exit_period}MA) & ATR Stop",
                "ok": atr_now > 0,
                "detail": f"{p.ma_exit_period}MA: {ma5:.5g} · ATR14: {atr_now:.5g}",
            },
        ]

        if not (is_long_dip or is_short_rip):
            if approaching_long:
                score = 55
                stage = "WAIT_ZONE"
                reason = f"Yükseliş trendinde ({p.ma_trend_period}MA üstü); RSI({p.rsi_period})={rsi2:.1f}, ≤{p.rsi_buy_threshold:g} dip bekleniyor"
            elif approaching_short:
                score = 55
                stage = "WAIT_ZONE"
                reason = f"Düşüş trendinde ({p.ma_trend_period}MA altı); RSI({p.rsi_period})={rsi2:.1f}, ≥{p.rsi_sell_threshold:g} bekleniyor"
            elif above_200:
                score = 35
                stage = "NO_ZONE"
                reason = f"{p.ma_trend_period}MA üstü trend olumlu ancak RSI({p.rsi_period})={rsi2:.1f} aşırı satım değil"
            else:
                score = 10
                stage = "NO_ZONE"
                reason = f"Fiyat {p.ma_trend_period}MA ({ma200:.5g}) altında — dip alımı filtresi kapalı"

            # Kurulum bölgesi olarak 200MA ile 5MA arasındaki dip bandını göster
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.NONE,
                score=score,
                stage_code=stage,
                reason=reason,
                atr14=atr_now,
                bar_time=last_bar.timestamp,
                zone_top=max(ma5, close_now) if above_200 else None,
                zone_bottom=ma200 if above_200 else None,
                score_breakdown={"trend_200ma": 35 if above_200 else 0, "rsi_pullback": 20 if stage == "WAIT_ZONE" else 0},
                checklist=checklist,
            )

        # Kurulum HAZIR!
        direction = Direction.BUY if is_long_dip else Direction.SELL
        risk_dist = max(atr_now * p.sl_atr_mult, abs(live - ma200) * 0.5) if atr_now > 0 else live * 0.01
        if direction == Direction.BUY:
            sl = live - risk_dist
            # TP1: 5MA hedefi (eğer fiyatın hemen üstündeyse en az 0.8*ATR veya R:R hedefi)
            sma5_tp = ma5 if ma5 > live + (0.25 * atr_now) else live + risk_dist * max(1.0, ctx.tp_r_multiple * 0.6)
            tp1 = sma5_tp if p.use_sma5_exit else (live + risk_dist * ctx.tp_r_multiple)
            tp2 = live + risk_dist * max(2.0, ctx.tp_r_multiple)
            deep_dip = rsi2 <= (p.rsi_buy_threshold * 0.5)
        else:
            sl = live + risk_dist
            sma5_tp = ma5 if ma5 < live - (0.25 * atr_now) else live - risk_dist * max(1.0, ctx.tp_r_multiple * 0.6)
            tp1 = sma5_tp if p.use_sma5_exit else (live - risk_dist * ctx.tp_r_multiple)
            tp2 = live - risk_dist * max(2.0, ctx.tp_r_multiple)
            deep_dip = rsi2 >= (100.0 - (100.0 - p.rsi_sell_threshold) * 0.5)

        score = 95 if deep_dip else 85
        bar_ts = int(last_bar.timestamp.timestamp())
        zkey = f"{ctx.symbol}|{self.id}|{direction.value}|{bar_ts}"

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=direction,
            score=score,
            stage_code="READY",
            reason=(
                f"{p.ma_trend_period}MA üstü {'derin ' if deep_dip else ''}dip alımı · "
                f"RSI({p.rsi_period})={rsi2:.1f} → hedef {p.ma_exit_period}MA ({ma5:.5g})"
                if direction == Direction.BUY
                else f"{p.ma_trend_period}MA altı aşırı alım · RSI({p.rsi_period})={rsi2:.1f} → hedef {p.ma_exit_period}MA"
            ),
            entry_price=live,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            atr14=atr_now,
            bar_time=last_bar.timestamp,
            zone_key=zkey,
            zone_top=max(ma5, live),
            zone_bottom=min(ma200, live),
            score_breakdown={"trend_200ma": 35, "rsi_extreme": 50, "deep_bonus": 10 if deep_dip else 0},
            checklist=checklist,
        )

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        """Yalnızca 200MA / 5MA çizgileri ve RSI(2) aşırı satım/alım işaretleri — sıfır SMC kutusu."""
        p: Rsi2Ma200Params = self.parse_params(ctx.params)  # type: ignore[assignment]
        out = empty_overlays(self.id)
        bars = ctx.bars
        n = len(bars)

        if n >= p.ma_exit_period + 2:
            out["indicator_lines"] = build_ma_overlay_lines(bars, p.ma_trend_period, p.ma_exit_period)

        if n >= p.ma_trend_period + 2:
            closes = np.array([b.close for b in bars], dtype=np.float64)
            sma_trend = compute_sma_array(closes, p.ma_trend_period)
            rsi_arr = compute_wilder_rsi_array(closes, p.rsi_period)
            start_i = max(p.ma_trend_period, n - 150)
            markers: list[dict[str, Any]] = []
            for i in range(start_i, n):
                ma200 = sma_trend[i]
                rv = rsi_arr[i]
                if np.isnan(ma200) or np.isnan(rv):
                    continue
                if closes[i] > ma200 and rv <= p.rsi_buy_threshold:
                    markers.append(
                        {
                            "time": int(bars[i].timestamp.timestamp()),
                            "position": "belowBar",
                            "shape": "arrowUp",
                            "color": "#10b981",
                            "text": f"RSI {rv:.0f}",
                        }
                    )
                elif p.allow_short and closes[i] < ma200 and rv >= p.rsi_sell_threshold:
                    markers.append(
                        {
                            "time": int(bars[i].timestamp.timestamp()),
                            "position": "aboveBar",
                            "shape": "arrowDown",
                            "color": "#ef4444",
                            "text": f"RSI {rv:.0f}",
                        }
                    )
            out["markers"] = markers[-20:]

        # 200MA–5MA arası kocaman sarı kutu grafiği kapatmasın; çizgiler zaten net görünüyor
        out["suppress_setup_zone_box"] = True
        out["layers_meta"] = [
            make_layer_meta(
                "indicators",
                f"{p.ma_trend_period}MA / {p.ma_exit_period}MA",
                default_visible=True,
                color="amber",
                count=len(out["indicator_lines"]),
            ),
            make_layer_meta(
                "markers",
                f"RSI({p.rsi_period}) Sinyali",
                default_visible=True,
                color="emerald",
                count=len(out["markers"]),
            ),
        ]
        return out
