"""API router'ları için ortak yardımcılar."""

from __future__ import annotations

from typing import Any

from fastapi import Request

from app.backend.api.state import AppContext
from app.backend.common.instruments import calculate_trade_metrics, infer_instrument_spec


def _ctx(request: Request) -> AppContext:
    return request.app.state.ctx


_EXIT_REASON_LABELS: dict[str, str] = {
    "TP1_HIT": "TP1 Hedefine Ulaştı",
    "TP_HIT": "Take Profit Hedefine Ulaştı",
    "SL_HIT": "Stop Loss Tetiklendi",
    "MANUAL_CLOSE": "Manuel Olarak Kapatıldı",
    "PANIC_CLOSE": "Acil Tümünü Kapat ile Kapatıldı",
}

_SIGNAL_REASON_LABELS: dict[str, str] = {
    "TTL_EXPIRED": "Sinyal Geçerlilik Süresi Doldu",
    "PRICE_DRIFT": "Fiyat Giriş Bölgesinden Uzaklaştı",
    "SL_TOUCHED": "Emir Açılmadan SL Seviyesine Değdi",
    "TP_TOUCHED": "Emir Açılmadan TP Hedefine Ulaştı",
    "USER_DISMISSED": "Kullanıcı Tarafından Reddedildi",
}


def _enrich_any_trade(
    trade: Any,
    open_by_id: dict[int, Any],
) -> dict[str, Any]:
    if trade.status == "OPEN" and trade.id in open_by_id:
        d = open_by_id[trade.id].model_dump(mode="json")
    else:
        ref_px = trade.exit_price if (trade.exit_price and trade.exit_price > 0) else trade.entry_price
        calc_pnl, tp_val, sl_risk, _, _, _ = calculate_trade_metrics(
            trade.symbol,
            trade.direction,
            trade.entry_price,
            ref_px,
            trade.stop_loss,
            trade.take_profit,
            trade.lot_size,
        )
        real_pnl = trade.pnl if trade.pnl is not None else calc_pnl
        r_mult = round(real_pnl / sl_risk, 2) if sl_risk > 0 else 0.0
        d = trade.model_copy(
            update={
                "sl_risk_usd": sl_risk,
                "tp_val_usd": tp_val,
                "r_multiple": r_mult,
            }
        ).model_dump(mode="json")
    risk_pts = abs(float(trade.entry_price) - float(trade.stop_loss))
    rew_pts = abs(float(trade.take_profit) - float(trade.entry_price))
    spec = infer_instrument_spec(trade.symbol)
    d["planned_rr"] = round(rew_pts / risk_pts, 2) if risk_pts > 0 else 0.0
    d["risk_pips"] = round(risk_pts / spec.pip_size, 1) if spec.pip_size > 0 else 0.0
    if trade.exit_time and trade.entry_time:
        dur_sec = max(0, int((trade.exit_time - trade.entry_time).total_seconds()))
        d["duration_min"] = round(dur_sec / 60.0, 1)
    else:
        d["duration_min"] = None
    if trade.exit_reason:
        d["exit_reason_label"] = _EXIT_REASON_LABELS.get(trade.exit_reason, trade.exit_reason)
    return d

