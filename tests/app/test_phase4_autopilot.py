"""Faz 4 testleri: Kalkanlar, Devre Kesici ayrımı, Fast-Tick SL/TP, Otopilot ve Çoklu Tarayıcı."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.backend.common.types import AutopilotConfig, Direction, SignalRecord, StrategyDecision, TradeRecord
from app.backend.engine.autopilot import PaperAutopilotEngine
from app.backend.engine.scanner import MultiAssetScanner
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.registry import StrategyRegistry


class _StubScanner(MultiAssetScanner):
    def __init__(self, decisions: list[StrategyDecision], clock):
        self.decisions = decisions
        self.clock = clock
        self.last_snapshot = {}

    async def scan_matrix(self, symbols, strategy_ids=None, timeframe="15m", strategy_params=None, tp_r_multiple=2.0):
        filtered = (
            [d for d in self.decisions if d.strategy_id in strategy_ids]
            if strategy_ids
            else list(self.decisions)
        )
        snap = {
            "updated_at": self.clock.now().isoformat(),
            "timeframe": timeframe,
            "strategies": [],
            "rows": [],
            "signals_count": sum(1 for d in filtered if d.setup in (Direction.BUY, Direction.SELL)),
        }
        self.last_snapshot = snap
        return snap, filtered


@pytest.mark.asyncio
async def test_autopilot_opens_closes_and_enforces_cooldown_and_zone(temp_db, sim_clock):
    reg = StrategyRegistry()
    router = MarketDataRouter()
    dec = StrategyDecision(
        strategy_id="bos_fvg_retest",
        strategy_name="BOS/CHoCH + FVG Retest",
        symbol="XAUUSD",
        timeframe="15m",
        setup=Direction.BUY,
        score=85,
        stage_code="READY",
        reason="Test FVG retest",
        entry_price=2500.0,
        stop_loss=2495.0,
        take_profit_1=2510.0,
        take_profit_2=2520.0,
        zone_key="XAUUSD|bos_fvg_retest|BUY|12345|2501|2499",
    )
    scanner = _StubScanner([dec], sim_clock)
    ap = PaperAutopilotEngine(db=temp_db, router=router, registry=reg, scanner=scanner, clock=sim_clock)

    # 1. Otopilot kapalıyken sinyal oluşur ama emir açılmaz
    res1 = await ap.run_cycle(price_overrides={"XAUUSD": 2500.0}, symbols_override=["XAUUSD"])
    assert res1["signals_created"] == 1
    assert res1["trades_opened"] == 0
    assert res1["traces"][0]["code"] == "AUTOPILOT_OFF"

    # 2. Otopilot açılınca aynı kurulum paper emre dönüşür
    cfg = ap.get_autopilot_config()
    cfg.enabled = True
    ap.save_autopilot_config(cfg)

    res2 = await ap.run_cycle(price_overrides={"XAUUSD": 2500.0}, symbols_override=["XAUUSD"])
    assert res2["trades_opened"] == 1
    assert res2["traces"][0]["code"] == "OPENED"
    open_trades = temp_db.get_open_trades()
    assert len(open_trades) == 1
    assert open_trades[0].lot_size == 1.0  # 50000 * 1% = 500$ / (5$ * 100 oz) = 1.0 lot

    # 3. Hızlı tick TP1'e değdiğinde pozisyon kapanır (+1000$) ve cooldown başlar
    closed = ap.manage_symbol_on_tick("XAUUSD", 2510.5)
    assert len(closed) == 1
    assert closed[0].exit_reason == "TP1_HIT"
    assert closed[0].pnl == 1000.0
    assert len(temp_db.get_open_trades()) == 0

    # 4. Hemen tekrar döngü çalışınca COOLDOWN bloklar
    res3 = await ap.run_cycle(price_overrides={"XAUUSD": 2500.0}, symbols_override=["XAUUSD"])
    assert res3["trades_opened"] == 0
    assert res3["traces"][0]["code"] == "COOLDOWN"

    # 5. Cooldown geçtikten sonra aynı zone_key ZONE_USED ile bloklar
    sim_clock.set(sim_clock.now() + timedelta(minutes=20))
    res4 = await ap.run_cycle(price_overrides={"XAUUSD": 2500.0}, symbols_override=["XAUUSD"])
    assert res4["trades_opened"] == 0
    assert res4["traces"][0]["code"] == "ZONE_USED"


@pytest.mark.asyncio
async def test_circuit_breaker_blocks_new_trades_but_still_manages_open_positions(temp_db, sim_clock):
    reg = StrategyRegistry()
    router = MarketDataRouter()
    dec = StrategyDecision(
        strategy_id="sweep_choch_reversal",
        strategy_name="Sweep + CHoCH",
        symbol="EURUSD",
        timeframe="15m",
        setup=Direction.BUY,
        score=85,
        stage_code="READY",
        entry_price=1.1000,
        stop_loss=1.0980,
        take_profit_1=1.1040,
        zone_key="EURUSD|sweep|BUY|999",
    )
    scanner = _StubScanner([dec], sim_clock)
    ap = PaperAutopilotEngine(db=temp_db, router=router, registry=reg, scanner=scanner, clock=sim_clock)
    ap.save_autopilot_config(AutopilotConfig(enabled=True, initial_balance=50000.0, daily_drawdown_limit_pct=3.0))

    # Bugün -1600$ zarar gerçekleşmiş -> devre kesici aktif (-1500$ limit aşıldı)
    loser = temp_db.create_trade(
        TradeRecord(
            signal_uid="LOSS-1",
            symbol="GBPUSD",
            strategy_id="sweep_choch_reversal",
            direction=Direction.BUY,
            entry_price=1.2500,
            stop_loss=1.2400,
            take_profit=1.2700,
            lot_size=1.0,
            entry_time=sim_clock.now() - timedelta(hours=1),
        )
    )
    temp_db.close_trade(loser.id, exit_price=1.2340, pnl=-1600.0, exit_reason="SL_HIT")

    # Açık bir XAUUSD pozisyonu olsun (SL'i 2495)
    open_t = temp_db.create_trade(
        TradeRecord(
            signal_uid="OPEN-1",
            symbol="XAUUSD",
            strategy_id="bos_fvg_retest",
            direction=Direction.BUY,
            entry_price=2500.0,
            stop_loss=2495.0,
            take_profit=2510.0,
            lot_size=0.5,
            entry_time=sim_clock.now() - timedelta(minutes=30),
        )
    )

    # Döngü çalışır: EURUSD yeni emri CIRCUIT ile engellenmeli AMA açık XAUUSD SL'den kapanmalı!
    res = await ap.run_cycle(price_overrides={"EURUSD": 1.1000, "XAUUSD": 2494.0}, symbols_override=["EURUSD"])
    assert res["circuit_locked"] is True
    assert res["trades_opened"] == 0
    assert res["trades_closed"] == 1
    assert res["traces"][0]["code"] == "CIRCUIT"
    assert temp_db.get_trade(open_t.id).status == "CLOSED"


@pytest.mark.asyncio
async def test_manual_signal_execution_works_when_autopilot_off(temp_db, sim_clock):
    reg = StrategyRegistry()
    router = MarketDataRouter()
    ap = PaperAutopilotEngine(db=temp_db, router=router, registry=reg, clock=sim_clock)

    sig = temp_db.record_signal(
        SignalRecord(
            signal_uid="MAN-1",
            symbol="EURUSD",
            strategy_id="bos_fvg_retest",
            strategy_name="BOS+FVG",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=1.1000,
            stop_loss=1.0980,
            take_profit_1=1.1040,
            take_profit_2=1.1080,
            score=85,
            created_at=sim_clock.now(),
            expires_at=sim_clock.now() + timedelta(minutes=60),
        )
    )
    out = await ap.execute_signal_manual(sig.id, price_override=1.1001)
    assert out["ok"] is True
    assert out["trade"]["symbol"] == "EURUSD"
    assert len(temp_db.get_open_trades()) == 1
