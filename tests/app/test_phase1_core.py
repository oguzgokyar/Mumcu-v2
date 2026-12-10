"""Faz 1 testleri: enstrüman PnL/lot, piyasa takvimi ve SQLite depolama."""

from __future__ import annotations

from datetime import datetime, timezone

from app.backend.common.instruments import (
    calculate_trade_metrics,
    infer_instrument_spec,
    risk_based_lot,
)
from app.backend.common.market_calendar import calendar_block
from app.backend.common.types import AssetClass, Direction, TradeRecord


def test_instrument_metrics_forex_xau_jpy_stock():
    # EURUSD: 1 lot, +0.0020 hareket -> +200 USD, 20 pips
    pnl, tp_val, sl_risk, tp_pips, sl_pips, pip = calculate_trade_metrics(
        "EURUSD", Direction.BUY, entry=1.1000, curr=1.1020, sl=1.0980, tp=1.1040, lot=1.0
    )
    assert pnl == 200.0
    assert tp_val == 400.0
    assert sl_risk == 200.0
    assert tp_pips == 40.0
    assert sl_pips == 20.0
    assert pip == 0.0001

    # XAUUSD: 0.5 lot (50 oz), +10 USD hareket -> +500 USD
    pnl, tp_val, sl_risk, _, _, _ = calculate_trade_metrics(
        "XAUUSD", Direction.BUY, entry=2500.0, curr=2510.0, sl=2494.0, tp=2512.0, lot=0.5
    )
    assert pnl == 500.0
    assert tp_val == 600.0
    assert sl_risk == 300.0

    # USDJPY: fiyat 150.00, +1.50 hareket, 1 lot -> (1.50 * 100000) / 150 = 1000 USD
    pnl, _, _, _, _, _ = calculate_trade_metrics(
        "USDJPY", Direction.BUY, entry=148.50, curr=150.00, sl=148.00, tp=150.00, lot=1.0
    )
    assert pnl == 1000.0

    # Hisse (AAPL): 100 pay, +2.50 hareket -> +250 USD
    pnl, _, sl_risk, _, _, _ = calculate_trade_metrics(
        "AAPL", Direction.BUY, entry=200.0, curr=202.5, sl=197.5, tp=205.0, lot=100.0
    )
    assert pnl == 250.0
    assert sl_risk == 250.0

    # Katalogda olmayan BIST hissesi çıkarımı
    spec = infer_instrument_spec("GARAN.IS")
    assert spec.asset_class == AssetClass.STOCK
    assert spec.provider == "yahoo"


def test_risk_based_lot():
    # 50.000$ kasa, %1 risk = 500$. XAUUSD 5$ SL -> 1 lot riski 500$ -> lot = 1.0
    lot = risk_based_lot("XAUUSD", Direction.BUY, entry=2500.0, sl=2495.0, equity=50000.0, risk_pct=1.0)
    assert lot == 1.0

    # Hisse (NVDA): 500$ bütçe, 5$ SL -> 100 pay
    lot_stock = risk_based_lot("NVDA", Direction.BUY, entry=120.0, sl=115.0, equity=50000.0, risk_pct=1.0)
    assert lot_stock == 100.0


def test_market_calendar_blocks():
    # Pazartesi 12:00 UTC -> açık
    assert calendar_block("XAUUSD", datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)) is None
    assert calendar_block("EURUSD", datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)) is None

    # Günlük rollover 21:00 UTC -> ROLLOVER
    res = calendar_block("EURUSD", datetime(2026, 6, 15, 21, 0, tzinfo=timezone.utc))
    assert res is not None and res[0] == "ROLLOVER"

    # Cumartesi -> MARKET_CLOSED
    res_sat = calendar_block("XAUUSD", datetime(2026, 6, 20, 10, 0, tzinfo=timezone.utc))
    assert res_sat is not None and res_sat[0] == "MARKET_CLOSED"

    # Hisse için 21:00 UTC rollover uygulanmaz (hafta içi açık)
    assert calendar_block("AAPL", datetime(2026, 6, 15, 21, 0, tzinfo=timezone.utc)) is None
    # Hisse hafta sonu kapalı
    res_stock_sat = calendar_block("AAPL", datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc))
    assert res_stock_sat is not None and res_stock_sat[0] == "MARKET_CLOSED"


def test_db_watchlist_and_trades_cache(temp_db, sim_clock):
    wl = temp_db.get_watchlist()
    assert "XAUUSD" in wl and "EURUSD" in wl

    temp_db.add_watchlist_symbol("GBPUSD")
    assert "GBPUSD" in temp_db.get_watchlist()
    temp_db.remove_watchlist_symbol("GBPUSD")
    assert "GBPUSD" not in temp_db.get_watchlist()

    trade = temp_db.create_trade(
        TradeRecord(
            signal_uid="sig-1",
            symbol="XAUUSD",
            strategy_id="bos_fvg_retest",
            strategy_name="BOS + FVG",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2500.0,
            stop_loss=2495.0,
            take_profit=2510.0,
            lot_size=0.5,
            entry_time=sim_clock.now(),
        )
    )
    assert trade.id is not None
    assert len(temp_db.get_open_trades()) == 1

    closed = temp_db.close_trade(trade.id, exit_price=2510.0, pnl=500.0, exit_reason="TP1_HIT")
    assert closed is not None and closed.status == "CLOSED"
    assert len(temp_db.get_open_trades()) == 0
    assert temp_db.get_realized_pnl_total() == 500.0
