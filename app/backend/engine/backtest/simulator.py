"""Tekil strateji kronolojik sıfır look-ahead simülasyon çekirdeği."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.backend.common.instruments import calculate_trade_metrics, infer_instrument_spec, normalize_symbol, risk_based_lot
from app.backend.common.market_calendar import calendar_block
from app.backend.common.market_context import detect_session, estimate_spread_pips
from app.backend.common.types import BacktestRequest, Direction, OHLCVBar, StrategyRiskConfig
from app.backend.engine.backtest.metrics import _compute_metrics, _compute_yearly_breakdown
from app.backend.engine.backtest.signals import _CausalPrecomputeCache, _make_causal_signal_fn
from app.backend.engine.news_calendar import EconomicCalendarService
from app.backend.strategies.base import BaseStrategy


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


def _resolve_sl_tp(
    *,
    entry_px: float,
    direction: Direction,
    raw_sl: float,
    raw_tp: float | None = None,
    atr_now: float,
    pip_size: float,
    risk_cfg: StrategyRiskConfig,
    fallback_tp_r: float,
) -> tuple[float, float] | None:
    """Stratejiye özel SL/TP politikasını uygular; yön tutarsızsa None döndürür."""
    sign = 1.0 if direction == Direction.BUY else -1.0

    # 1. Stop Loss
    if risk_cfg.sl_mode == "strategy":
        sl = float(raw_sl)
    elif risk_cfg.sl_mode == "atr":
        mult = float(risk_cfg.sl_value or 1.5)
        sl = entry_px - sign * mult * atr_now if atr_now > 0 else float(raw_sl)
    elif risk_cfg.sl_mode == "pips":
        pips = float(risk_cfg.sl_value or 20.0)
        sl = entry_px - sign * pips * pip_size
    else:  # "pct"
        pct = float(risk_cfg.sl_value or 0.5)
        sl = entry_px - sign * (entry_px * (pct / 100.0))

    if direction == Direction.BUY and sl >= entry_px:
        return None
    if direction == Direction.SELL and sl <= entry_px:
        return None

    risk_dist = abs(entry_px - sl)
    if risk_dist <= 0:
        return None

    # 2. Take Profit (strateji yapısal likidite TP ürettiyse ve dolum anında R:R >= 1.15 korunuyorsa onu kullan)
    if risk_cfg.tp_mode == "rr":
        if risk_cfg.tp_value is None and raw_tp is not None:
            if (direction == Direction.BUY and raw_tp <= entry_px) or (
                direction == Direction.SELL and raw_tp >= entry_px
            ):
                return None
            fill_rr = abs(float(raw_tp) - entry_px) / risk_dist
            if fill_rr < 1.15:
                # Açılış boşluğu (gap) nedeniyle dış likidite hedefine mesafe < 1.15R altına düştüyse bozuk R:R ile girme
                return None
            tp = float(raw_tp)
        else:
            rr = float(risk_cfg.tp_value or fallback_tp_r)
            tp = entry_px + sign * risk_dist * rr
    elif risk_cfg.tp_mode == "atr":
        mult = float(risk_cfg.tp_value or 3.0)
        tp = entry_px + sign * (mult * atr_now if atr_now > 0 else risk_dist * fallback_tp_r)
    elif risk_cfg.tp_mode == "pips":
        pips = float(risk_cfg.tp_value or 40.0)
        tp = entry_px + sign * pips * pip_size
    else:  # "pct"
        pct = float(risk_cfg.tp_value or 1.0)
        tp = entry_px + sign * (entry_px * (pct / 100.0))

    return sl, tp


def _empty_strategy_result(
    strategy: BaseStrategy,
    params: dict[str, Any],
    initial_balance: float,
    timeframe: str,
    warning: str,
    bars_count: int = 0,
    risk_config: StrategyRiskConfig | None = None,
    fallback_tp_r: float = 2.0,
) -> dict[str, Any]:
    eff_risk = risk_config or StrategyRiskConfig()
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
        "risk_config": eff_risk.model_dump(),
        "sl_tp_label": eff_risk.describe(fallback_tp_r),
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
    risk_config: StrategyRiskConfig | None = None,
    htf_datasets: dict[str, list[OHLCVBar]] | None = None,
) -> dict[str, Any]:
    spec = infer_instrument_spec(req.symbol)
    n = len(bars)
    eff_tf = (timeframe or req.timeframe).lower()
    is_daily_tf = eff_tf in ("1d", "1w")
    eff_risk = risk_config or StrategyRiskConfig()
    warmup = min(80, max(45, n // 20))

    signal_fn, dynamic_exit_fn = _make_causal_signal_fn(
        strategy,
        bars,
        req,
        params,
        cache,
        timeframe=eff_tf,
        htf_datasets=htf_datasets,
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

        # 1. Açık pozisyonun bar içi SL/TP kontrolü (önce SL — muhafazakâr kural) + MFE/MAE takibi
        if open_pos is not None:
            direction: Direction = open_pos["direction"]
            sl = open_pos["stop_loss"]
            tp = open_pos["take_profit"]
            exit_reason: str | None = None
            exit_price: float | None = None

            if direction == Direction.BUY:
                if bar.high > open_pos["best_price"]:
                    open_pos["best_price"] = bar.high
                if bar.low < open_pos["worst_price"]:
                    open_pos["worst_price"] = bar.low
            else:
                if bar.low < open_pos["best_price"]:
                    open_pos["best_price"] = bar.low
                if bar.high > open_pos["worst_price"]:
                    open_pos["worst_price"] = bar.high

            exit_slip = _half_spread_price(bar.timestamp)
            active_trail = open_pos.get("trail_sl") if i > open_pos["entry_idx"] else None
            if direction == Direction.BUY:
                if bar.open <= sl:
                    exit_reason, exit_price = "SL_HIT", bar.open - exit_slip
                elif active_trail is not None and bar.open <= active_trail:
                    exit_reason, exit_price = "TRAIL_SL", bar.open - exit_slip
                elif bar.low <= sl:
                    exit_reason, exit_price = "SL_HIT", sl - exit_slip
                elif active_trail is not None and bar.low <= active_trail:
                    exit_reason, exit_price = "TRAIL_SL", float(active_trail) - exit_slip
                elif bar.open >= tp:
                    exit_reason, exit_price = "TP1_HIT", bar.open
                elif bar.high >= tp:
                    exit_reason, exit_price = "TP1_HIT", tp
            else:
                if bar.open >= sl:
                    exit_reason, exit_price = "SL_HIT", bar.open + exit_slip
                elif active_trail is not None and bar.open >= active_trail:
                    exit_reason, exit_price = "TRAIL_SL", bar.open + exit_slip
                elif bar.high >= sl:
                    exit_reason, exit_price = "SL_HIT", sl + exit_slip
                elif active_trail is not None and bar.high >= active_trail:
                    exit_reason, exit_price = "TRAIL_SL", float(active_trail) + exit_slip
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
                r_dist = max(1e-9, abs(open_pos["entry_price"] - sl))
                if direction == Direction.BUY:
                    mfe_r = round(max(0.0, (open_pos["best_price"] - open_pos["entry_price"]) / r_dist), 2)
                    mae_r = round(min(0.0, (open_pos["worst_price"] - open_pos["entry_price"]) / r_dist), 2)
                else:
                    mfe_r = round(max(0.0, (open_pos["entry_price"] - open_pos["best_price"]) / r_dist), 2)
                    mae_r = round(min(0.0, (open_pos["entry_price"] - open_pos["worst_price"]) / r_dist), 2)
                trades.append(
                    {
                        "id": len(trades) + 1,
                        "strategy_id": strategy.id,
                        "strategy_name": strategy.name,
                        "symbol": normalize_symbol(req.symbol),
                        "timeframe": eff_tf,
                        "direction": direction.value,
                        "entry_time": open_pos["entry_time"],
                        "exit_time": int(bar.timestamp.timestamp()),
                        "year": bar.timestamp.year,
                        "hold_bars": max(1, i - open_pos["entry_idx"]),
                        "entry_price": round(open_pos["entry_price"], spec.digits),
                        "exit_price": round(exit_price, spec.digits),
                        "stop_loss": round(sl, spec.digits),
                        "take_profit": round(tp, spec.digits),
                        "lot_size": open_pos["lot_size"],
                        "gross_pnl": gross_pnl,
                        "fee": fee,
                        "pnl": net_pnl,
                        "r_multiple": r_mult,
                        "mfe_r": mfe_r,
                        "mae_r": mae_r,
                        "exit_reason": exit_reason,
                        "reason": open_pos["reason"],
                        "tags": [],
                        "note": "",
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

        raw_tp: float | None = None
        sig_meta: dict[str, Any] | None = None
        if len(sig) == 4:
            sig_dir, sl, zone_key, reason = sig
        elif len(sig) == 5:
            sig_dir, sl, zone_key, reason, raw_tp = sig
        else:
            sig_dir, sl, zone_key, reason, raw_tp, sig_meta = sig
        if zone_key and zone_key in used_zones:
            continue

        next_bar = bars[i + 1]
        entry_slip = _half_spread_price(next_bar.timestamp)
        entry_px = next_bar.open + entry_slip if sig_dir == Direction.BUY else next_bar.open - entry_slip
        atr_now = float(cache.atr[i]) if i < len(cache.atr) else 0.0
        resolved = _resolve_sl_tp(
            entry_px=entry_px,
            direction=sig_dir,
            raw_sl=sl,
            raw_tp=raw_tp,
            atr_now=atr_now,
            pip_size=spec.pip_size,
            risk_cfg=eff_risk,
            fallback_tp_r=req.tp_r_multiple,
        )
        if resolved is None:
            continue
        sl, tp = resolved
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
            "best_price": entry_px,
            "worst_price": entry_px,
            "meta": sig_meta,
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
        r_dist = max(1e-9, abs(open_pos["entry_price"] - open_pos["stop_loss"]))
        if open_pos["direction"] == Direction.BUY:
            mfe_r = round(max(0.0, (open_pos["best_price"] - open_pos["entry_price"]) / r_dist), 2)
            mae_r = round(min(0.0, (open_pos["worst_price"] - open_pos["entry_price"]) / r_dist), 2)
        else:
            mfe_r = round(max(0.0, (open_pos["entry_price"] - open_pos["best_price"]) / r_dist), 2)
            mae_r = round(min(0.0, (open_pos["entry_price"] - open_pos["worst_price"]) / r_dist), 2)
        trades.append(
            {
                "id": len(trades) + 1,
                "strategy_id": strategy.id,
                "strategy_name": strategy.name,
                "symbol": normalize_symbol(req.symbol),
                "timeframe": eff_tf,
                "direction": open_pos["direction"].value,
                "entry_time": open_pos["entry_time"],
                "exit_time": int(last_bar.timestamp.timestamp()),
                "year": last_bar.timestamp.year,
                "hold_bars": max(1, (n - 1) - open_pos["entry_idx"]),
                "entry_price": round(open_pos["entry_price"], spec.digits),
                "exit_price": round(last_bar.close, spec.digits),
                "stop_loss": round(open_pos["stop_loss"], spec.digits),
                "take_profit": round(open_pos["take_profit"], spec.digits),
                "lot_size": open_pos["lot_size"],
                "gross_pnl": gross_pnl,
                "fee": fee,
                "pnl": net_pnl,
                "r_multiple": r_mult,
                "mfe_r": mfe_r,
                "mae_r": mae_r,
                "exit_reason": "EOD_CLOSE",
                "reason": open_pos["reason"],
                "tags": [],
                "note": "",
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
        "risk_config": eff_risk.model_dump(),
        "sl_tp_label": eff_risk.describe(req.tp_r_multiple),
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


