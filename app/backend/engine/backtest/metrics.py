"""Backtest performans metrikleri, yıllık kırılım ve çoklu sembol birleştirme."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any


def _compute_yearly_breakdown(trades: list[dict[str, Any]], initial_balance: float) -> list[dict[str, Any]]:
    by_year: dict[int, list[dict[str, Any]]] = {}
    for t in trades:
        y = int(t.get("year") or datetime.fromtimestamp(t["exit_time"], tz=timezone.utc).year)
        by_year.setdefault(y, []).append(t)

    rows: list[dict[str, Any]] = []
    running_eq = initial_balance
    for y in sorted(by_year):
        grp = by_year[y]
        start_eq = running_eq
        net = round(sum(t["pnl"] for t in grp), 2)
        wins = sum(1 for t in grp if t["pnl"] > 0)
        gp = sum(t["pnl"] for t in grp if t["pnl"] > 0)
        gl = abs(sum(t["pnl"] for t in grp if t["pnl"] < 0))
        pf = round(gp / gl, 2) if gl > 0 else (99.0 if gp > 0 else 0.0)
        avg_r = round(sum(t["r_multiple"] for t in grp) / len(grp), 2) if grp else 0.0
        ret_pct = round((net / start_eq) * 100.0, 2) if start_eq > 0 else 0.0
        running_eq = round(running_eq + net, 2)
        rows.append(
            {
                "year": y,
                "trades": len(grp),
                "wins": wins,
                "win_rate_pct": round((wins / len(grp)) * 100.0, 1) if grp else 0.0,
                "net_pnl": net,
                "return_pct": ret_pct,
                "profit_factor": pf,
                "avg_r": avg_r,
            }
        )
    return rows


def _compute_metrics(
    trades: list[dict[str, Any]],
    initial_balance: float,
    final_balance: float,
    max_dd_usd: float,
    max_dd_pct: float,
) -> dict[str, Any]:
    total = len(trades)
    net_pnl = round(final_balance - initial_balance, 2)
    net_ret = round((net_pnl / initial_balance) * 100.0, 2) if initial_balance > 0 else 0.0

    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    gross_pnl_total = round(sum(t.get("gross_pnl", t["pnl"]) for t in trades), 2)
    total_fees = round(sum(t.get("fee", 0.0) for t in trades), 2)

    avg_win_usd = round(gross_profit / len(wins), 2) if wins else 0.0
    avg_loss_usd = round(-gross_loss / len(losses), 2) if losses else 0.0
    avg_win_r = round(sum(t["r_multiple"] for t in wins) / len(wins), 2) if wins else 0.0
    avg_loss_r = round(sum(t["r_multiple"] for t in losses) / len(losses), 2) if losses else 0.0
    payoff_ratio = round(avg_win_usd / abs(avg_loss_usd), 2) if avg_loss_usd != 0 else 0.0

    win_rate = round((len(wins) / total) * 100.0, 2) if total > 0 else 0.0
    if gross_loss > 0:
        profit_factor = round(gross_profit / gross_loss, 2)
    elif gross_profit > 0:
        profit_factor = 99.0
    else:
        profit_factor = 0.0

    r_vals = [t["r_multiple"] for t in trades]
    avg_r = round(sum(r_vals) / total, 3) if total > 0 else 0.0
    expectancy = round(net_pnl / total, 2) if total > 0 else 0.0

    sharpe = 0.0
    if total >= 2:
        mean_r = sum(r_vals) / total
        var = sum((x - mean_r) ** 2 for x in r_vals) / (total - 1)
        std = math.sqrt(var)
        if std > 0:
            sharpe = round((mean_r / std) * math.sqrt(total), 2)

    return {
        "initial_balance": round(initial_balance, 2),
        "final_balance": round(final_balance, 2),
        "gross_pnl": gross_pnl_total,
        "total_fees": total_fees,
        "net_pnl": net_pnl,
        "net_return_pct": net_ret,
        "total_trades": total,
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate_pct": win_rate,
        "avg_win_usd": avg_win_usd,
        "avg_loss_usd": avg_loss_usd,
        "avg_win_r": avg_win_r,
        "avg_loss_r": avg_loss_r,
        "payoff_ratio": payoff_ratio,
        "profit_factor": profit_factor,
        "max_drawdown_usd": round(max_dd_usd, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "avg_r": avg_r,
        "expectancy_usd": expectancy,
        "sharpe_ratio": sharpe,
    }


def _aggregate_multi_symbol_strategy(
    per_symbol: list[tuple[str, dict[str, Any]]],
    initial_balance: float,
) -> dict[str, Any]:
    """Birden fazla paritenin tek strateji sonuçlarını kronolojik portföy olarak birleştirir."""
    first_res = per_symbol[0][1]
    merged_trades: list[dict[str, Any]] = []
    symbol_breakdown: list[dict[str, Any]] = []
    blocked_news = 0
    blocked_cal = 0
    blocked_sess = 0
    spread_vals: list[float] = []
    total_bars = 0
    total_warmup = 0
    warnings_list: list[str] = []
    start_times: list[str] = []
    end_times: list[str] = []
    cov_years_list: list[float] = []

    for sym, res in per_symbol:
        total_bars += int(res.get("bars_count") or 0)
        total_warmup += int(res.get("warmup_bars") or 0)
        if res.get("start_time"):
            start_times.append(str(res["start_time"]))
        if res.get("end_time"):
            end_times.append(str(res["end_time"]))
        if res.get("coverage_years"):
            cov_years_list.append(float(res["coverage_years"]))
        if res.get("warning"):
            warnings_list.append(f"{sym}: {res['warning']}")

        sh = res.get("shield_stats") or {}
        blocked_news += int(sh.get("blocked_by_news") or 0)
        blocked_cal += int(sh.get("blocked_by_calendar") or 0)
        blocked_sess += int(sh.get("blocked_by_session") or 0)
        if sh.get("avg_spread_pips") is not None:
            spread_vals.append(float(sh["avg_spread_pips"]))

        for t in res.get("trades") or []:
            merged_trades.append({**t, "symbol": t.get("symbol") or sym})

        symbol_breakdown.append(
            {
                "symbol": sym,
                "bars_count": int(res.get("bars_count") or 0),
                "coverage_years": float(res.get("coverage_years") or 0.0),
                "warning": res.get("warning"),
                "metrics": res["metrics"],
                "shield_stats": sh,
                "yearly_breakdown": res.get("yearly_breakdown") or [],
                "equity_curve": res.get("equity_curve") or [],
            }
        )

    merged_trades.sort(key=lambda t: (int(t.get("exit_time") or 0), int(t.get("entry_time") or 0), str(t.get("symbol") or "")))
    for idx, t in enumerate(merged_trades, start=1):
        t["id"] = idx

    # Portföy birleşik equity eğrisi & gerçek max drawdown
    equity = float(initial_balance)
    peak_equity = equity
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    equity_curve: list[dict[str, Any]] = []
    if merged_trades:
        first_t = int(merged_trades[0]["entry_time"])
        equity_curve.append({"time": first_t, "equity": round(equity, 2), "drawdown_pct": 0.0})
    for t in merged_trades:
        equity = round(equity + float(t["pnl"]), 2)
        if equity > peak_equity:
            peak_equity = equity
        dd_usd = max(0.0, peak_equity - equity)
        dd_pct = round((dd_usd / peak_equity) * 100.0, 2) if peak_equity > 0 else 0.0
        if dd_usd > max_dd_usd:
            max_dd_usd = dd_usd
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
        equity_curve.append(
            {
                "time": int(t["exit_time"]),
                "equity": equity,
                "drawdown_pct": dd_pct,
            }
        )

    metrics = _compute_metrics(merged_trades, initial_balance, equity, max_dd_usd, max_dd_pct)
    yearly = _compute_yearly_breakdown(merged_trades, initial_balance)
    avg_spread = round(sum(spread_vals) / len(spread_vals), 2) if spread_vals else 0.0

    return {
        "strategy_id": first_res["strategy_id"],
        "strategy_name": first_res["strategy_name"],
        "timeframe": first_res["timeframe"],
        "bars_count": total_bars,
        "warmup_bars": total_warmup,
        "coverage_years": max(cov_years_list) if cov_years_list else 0.0,
        "start_time": min(start_times) if start_times else None,
        "end_time": max(end_times) if end_times else None,
        "warning": " · ".join(warnings_list) if warnings_list else None,
        "params": first_res["params"],
        "risk_config": first_res.get("risk_config"),
        "sl_tp_label": first_res.get("sl_tp_label"),
        "overlays": first_res.get("overlays"),
        "metrics": metrics,
        "shield_stats": {
            "blocked_by_news": blocked_news,
            "blocked_by_calendar": blocked_cal,
            "blocked_by_session": blocked_sess,
            "avg_spread_pips": avg_spread,
        },
        "yearly_breakdown": yearly,
        "equity_curve": equity_curve,
        "trades": merged_trades,
        "symbol_breakdown": symbol_breakdown,
    }


def _parse_date_opt(val: str | None) -> datetime | None:
    if not val:
        return None
    dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


