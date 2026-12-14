"""Tek Karar Zinciri yardımcıları (canlı otopilot, manuel uygulama ve backtest ortak)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from app.backend.common.instruments import infer_instrument_spec
from app.backend.common.types import Direction, SignalRecord, StrategyDecision


def compute_expires_at(
    now_utc: datetime,
    symbol: str,
    *,
    cap_at_next_h1_close: bool = True,
) -> datetime:
    """min(oluşturma + sembol TTL'i, sinyal mumunu izleyen H1 mumunun kapanışı)."""
    spec = infer_instrument_spec(symbol)
    expires = now_utc + timedelta(minutes=spec.signal_ttl_min)
    if cap_at_next_h1_close:
        h1_open = now_utc.replace(minute=0, second=0, microsecond=0)
        expires = min(expires, h1_open + timedelta(hours=2))
    return expires


def build_signal_from_decision(
    decision: StrategyDecision,
    now_utc: datetime,
    uid_prefix: str = "SIG",
    *,
    cap_at_next_h1_close: bool = True,
) -> SignalRecord:
    assert decision.setup in (Direction.BUY, Direction.SELL)
    assert decision.entry_price is not None
    assert decision.stop_loss is not None
    assert decision.take_profit_1 is not None
    tp2 = decision.take_profit_2 if decision.take_profit_2 is not None else decision.take_profit_1
    uid = f"{uid_prefix}-{uuid.uuid4().hex[:10].upper()}"
    return SignalRecord(
        signal_uid=uid,
        symbol=decision.symbol,
        strategy_id=decision.strategy_id,
        strategy_name=decision.strategy_name,
        timeframe=decision.timeframe,
        direction=decision.setup,
        entry_price=decision.entry_price,
        stop_loss=decision.stop_loss,
        take_profit_1=decision.take_profit_1,
        take_profit_2=tp2,
        score=decision.score,
        reason=decision.reason,
        status="ACTIVE",
        created_at=now_utc,
        expires_at=compute_expires_at(
            now_utc,
            decision.symbol,
            cap_at_next_h1_close=cap_at_next_h1_close,
        ),
        zone_key=decision.zone_key,
        checklist=list(decision.checklist or []),
    )


def evaluate_signal_lifecycle(
    sig: SignalRecord,
    now_utc: datetime,
    live_price: float | None,
    max_drift_r: float = 0.35,
) -> str | None:
    """
    Aktif sinyalin geçersizleşme nedenini döndürür (geçerliyse None):
    SL_TOUCHED -> TP_TOUCHED -> PRICE_DRIFT -> TTL_EXPIRED
    """
    if live_price is not None and live_price > 0:
        if sig.direction == Direction.BUY:
            if live_price <= sig.stop_loss:
                return "SL_TOUCHED"
            if live_price >= sig.take_profit_1:
                return "TP_TOUCHED"
        else:
            if live_price >= sig.stop_loss:
                return "SL_TOUCHED"
            if live_price <= sig.take_profit_1:
                return "TP_TOUCHED"

        risk_dist = abs(sig.entry_price - sig.stop_loss)
        if risk_dist > 0:
            drift_r = abs(live_price - sig.entry_price) / risk_dist
            if drift_r > max_drift_r:
                return "PRICE_DRIFT"

    if sig.expires_at is not None and now_utc >= sig.expires_at:
        return "TTL_EXPIRED"

    return None
