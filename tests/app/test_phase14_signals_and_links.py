"""Faz 14 testleri: Sinyaller sayfası ortak kokpit API'si, tek kaynaklı grafik hattı,
5 yeni global/kalkan ayarı ve SPA özel derin bağlantı (deep-link) sunumu."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.backend.common.types import Direction, OHLCVBar, SignalRecord, TradeRecord
from app.backend.main import create_app


def _make_bars(symbol: str, timeframe: str, start: datetime, count: int = 260) -> list[OHLCVBar]:
    step = timedelta(minutes=15) if timeframe == "15m" else timedelta(hours=1)
    bars: list[OHLCVBar] = []
    px = 2400.0
    for i in range(count):
        wave = ((i % 18) - 9) * 0.7
        o = px
        c = round(px + wave * 0.3 + (0.45 if i % 2 == 0 else -0.35), 2)
        h = round(max(o, c) + 2.2, 2)
        l = round(min(o, c) - 2.1, 2)
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timeframe=timeframe,
                timestamp=start + step * i,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=100.0 + i,
                is_open=False,
            )
        )
        px = c
    return bars


def test_signals_feed_and_cockpit_for_open_closed_and_expired_items(temp_db, sim_clock, monkeypatch):
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    ctx = app.state.ctx

    base_dt = datetime(2026, 6, 12, 6, 0, tzinfo=timezone.utc)
    synthetic = _make_bars("XAUUSD", "15m", base_dt, count=260)

    async def _fake_get_bars(symbol, timeframe="15m", limit=300, closed_only=False, **kwargs):
        return synthetic[-limit:], "biquote_rest"

    async def _fake_load_bars(symbol, timeframe="15m", **kwargs):
        return synthetic, {"source": "archive"}

    monkeypatch.setattr(ctx.router, "get_bars", _fake_get_bars)
    monkeypatch.setattr(ctx.router.archive, "load_bars", _fake_load_bars)

    entry_dt = synthetic[180].timestamp + timedelta(seconds=25)
    exit_dt = synthetic[192].timestamp

    # 1. Kayıt anı checklist içeren sinyal ve ondan açılıp kapanmış geçmiş işlem
    sig_closed = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-CLOSED0001",
            symbol="XAUUSD",
            strategy_id="bos_fvg_retest",
            strategy_name="BOS/CHoCH + FVG Retest",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2405.0,
            stop_loss=2399.0,
            take_profit_1=2417.0,
            take_profit_2=2429.0,
            score=86,
            reason="Bullish BOS + FVG retest onayı",
            created_at=entry_dt,
            expires_at=entry_dt + timedelta(minutes=30),
            zone_key="XAUUSD|bos_fvg_retest|BUY|1",
            checklist=[
                {"step": "Yapı Kırılımı (BOS)", "ok": True, "detail": "Yukarı kırılım onaylandı"},
                {"step": "FVG Retest", "ok": True, "detail": "Fiyat FVG bölgesine değdi"},
            ],
        )
    )
    assert len(sig_closed.checklist) == 2

    tr_closed = temp_db.create_trade(
        TradeRecord(
            signal_uid="SIG-CLOSED0001",
            symbol="XAUUSD",
            strategy_id="bos_fvg_retest",
            strategy_name="BOS/CHoCH + FVG Retest",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2405.0,
            stop_loss=2399.0,
            take_profit=2417.0,
            lot_size=0.5,
            entry_time=entry_dt,
        )
    )
    temp_db.update_signal_status(sig_closed.id, "EXECUTED")
    temp_db.log_audit(
        category="TRADE",
        event_type="TRADE_OPENED",
        summary="XAUUSD BUY açıldı",
        symbol="XAUUSD",
        strategy_id="bos_fvg_retest",
        signal_uid="SIG-CLOSED0001",
        trade_id=tr_closed.id,
    )
    closed_rec = temp_db.close_trade(
        trade_id=tr_closed.id,
        exit_price=2417.0,
        pnl=600.0,
        exit_reason="TP1_HIT",
        exit_time=exit_dt,
    )
    assert closed_rec is not None
    temp_db.log_audit(
        category="TRADE",
        event_type="TRADE_CLOSED",
        summary="XAUUSD BUY TP1 kapandı",
        severity="SUCCESS",
        symbol="XAUUSD",
        strategy_id="bos_fvg_retest",
        signal_uid="SIG-CLOSED0001",
        trade_id=tr_closed.id,
    )

    # 2. Açık (etkin) işlem
    sig_open = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-OPEN00002",
            symbol="XAUUSD",
            strategy_id="ob_liquidity_sweep",
            strategy_name="Order Block + Liquidity",
            timeframe="15m",
            direction=Direction.SELL,
            entry_price=2412.0,
            stop_loss=2418.0,
            take_profit_1=2400.0,
            take_profit_2=2392.0,
            score=79,
            reason="Bearish OB + likidite süpürmesi",
            created_at=synthetic[245].timestamp,
            expires_at=synthetic[245].timestamp + timedelta(minutes=30),
            zone_key="XAUUSD|ob_liquidity_sweep|SELL|2",
        )
    )
    tr_open = temp_db.create_trade(
        TradeRecord(
            signal_uid=sig_open.signal_uid,
            symbol="XAUUSD",
            strategy_id="ob_liquidity_sweep",
            strategy_name="Order Block + Liquidity",
            timeframe="15m",
            direction=Direction.SELL,
            entry_price=2412.0,
            stop_loss=2418.0,
            take_profit=2400.0,
            lot_size=0.4,
            entry_time=synthetic[245].timestamp,
        )
    )

    # 3. Süresi dolmuş (emre dönüşmemiş) geçmiş sinyal
    sig_exp = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-EXPIRED03",
            symbol="XAUUSD",
            strategy_id="sweep_choch_reversal",
            strategy_name="Sweep + CHoCH Reversal",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2401.0,
            stop_loss=2395.0,
            take_profit_1=2413.0,
            take_profit_2=2420.0,
            score=74,
            reason="Likidite alımı sonrası CHoCH",
            created_at=synthetic[160].timestamp,
            expires_at=synthetic[165].timestamp,
            zone_key="XAUUSD|sweep_choch_reversal|BUY|3",
        )
    )
    temp_db.update_signal_status(sig_exp.id, "EXPIRED", invalidation_reason="TTL_EXPIRED")

    with TestClient(app) as client:
        # Feed uç noktası
        feed = client.get("/api/v1/signals/feed")
        assert feed.status_code == 200
        f_body = feed.json()
        assert len(f_body["trades"]) == 2
        assert f_body["trades"][0]["status"] == "OPEN"
        closed_in_feed = next(t for t in f_body["trades"] if t["id"] == tr_closed.id)
        assert closed_in_feed["r_multiple"] == 2.0
        assert closed_in_feed["planned_rr"] == 2.0
        assert closed_in_feed["exit_reason_label"] == "TP1 Hedefine Ulaştı"
        assert closed_in_feed["signal_score"] == 86

        # Geçmiş işlem kokpit incelemesi (kendi emir stratejisi + o anki tüm stratejiler)
        r_closed = client.get(f"/api/v1/signals/cockpit?kind=trade&ref={tr_closed.id}")
        assert r_closed.status_code == 200
        c_body = r_closed.json()
        assert c_body["resolved_kind"] == "trade"
        assert c_body["is_live"] is False
        assert c_body["own_strategy_id"] == "bos_fvg_retest"
        assert c_body["selected_strategy_id"] == "bos_fvg_retest"
        assert len(c_body["bars"]) >= 60
        assert c_body["overlays"]["strategy_id"] == "bos_fvg_retest"
        assert c_body["chart_trade"] is not None
        assert c_body["chart_trade"]["pnl"] == 600.0
        assert c_body["decision"]["score"] == 86
        assert len(c_body["decision"]["checklist"]) >= 2
        # Diğer stratejilerin o andaki durumları da mevcut olmalı
        assert len(c_body["all_decisions"]) >= 5
        assert len(c_body["audit_timeline"]) == 2

        # Aynı geçmiş işlem üzerinde başka bir stratejinin o andaki merceğine geçiş
        r_lens = client.get(
            f"/api/v1/signals/cockpit?kind=trade&ref={tr_closed.id}&strategy_id=ob_liquidity_sweep"
        )
        assert r_lens.status_code == 200
        l_body = r_lens.json()
        assert l_body["own_strategy_id"] == "bos_fvg_retest"
        assert l_body["selected_strategy_id"] == "ob_liquidity_sweep"
        assert l_body["overlays"]["strategy_id"] == "ob_liquidity_sweep"

        # Paylaşılan etkin işlem linki (kind=position) kapandıktan sonra açılırsa kırılmamalı
        r_graceful = client.get(f"/api/v1/signals/cockpit?kind=position&ref={tr_closed.id}")
        assert r_graceful.status_code == 200
        assert r_graceful.json()["resolved_kind"] == "trade"
        assert r_graceful.json()["lifecycle_note"] is not None

        # Etkin (açık) işlem kokpiti
        r_open = client.get(f"/api/v1/signals/cockpit?kind=position&ref={tr_open.id}")
        assert r_open.status_code == 200
        o_body = r_open.json()
        assert o_body["resolved_kind"] == "position"
        assert o_body["is_live"] is True
        assert len(o_body["open_positions"]) == 1
        assert o_body["chart_trade"] is None

        # Süresi dolmuş geçmiş sinyal kokpiti (önceki ve sonraki >=50 mum kontrolü)
        r_sig = client.get("/api/v1/signals/cockpit?kind=signal&ref=SIG-EXPIRED03")
        assert r_sig.status_code == 200
        s_body = r_sig.json()
        assert s_body["resolved_kind"] == "signal"
        assert s_body["signal"]["invalidation_label"] == "Sinyal Geçerlilik Süresi Doldu"
        sig_ep = int(synthetic[160].timestamp.timestamp())
        bars_before_cnt = sum(1 for b in s_body["bars"] if b["time"] < sig_ep)
        bars_after_cnt = sum(1 for b in s_body["bars"] if b["time"] > sig_ep)
        assert bars_before_cnt >= 50
        assert bars_after_cnt >= 50


def test_five_new_global_and_shield_settings_and_spa_deep_links(temp_db, sim_clock):
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    with TestClient(app) as client:
        cur = client.get("/api/v1/settings/global").json()["settings"]
        cur["include_open_stop_risk"] = False
        cur["shields"]["block_holidays"] = False
        cur["shields"]["block_weekly_open"] = False
        cur["shields"]["max_signal_drift_r"] = 0.45
        cur["shields"]["cap_at_next_h1_close"] = False

        put_r = client.put("/api/v1/settings/global", json=cur)
        assert put_r.status_code == 200
        saved = put_r.json()["settings"]
        assert saved["include_open_stop_risk"] is False
        assert saved["shields"]["block_holidays"] is False
        assert saved["shields"]["block_weekly_open"] is False
        assert saved["shields"]["max_signal_drift_r"] == 0.45
        assert saved["shields"]["cap_at_next_h1_close"] is False

        # Derlenmiş frontend mevcutsa tüm özel paylaşım rotaları SPA index.html döndürmeli
        from app.backend.main import FRONTEND_DIST

        if (FRONTEND_DIST / "index.html").exists():
            for path in (
                "/live/THYAO.IS/15m/bos_fvg_retest",
                "/signals",
                "/signals/positions/14",
                "/signals/trades/14",
                "/signals/items/SIG-CLOSED0001",
                "/backtest/runs/BT-123456/bos_fvg_retest/trades/7",
                "/backtest/trade/BT-123456:bos_fvg_retest:7",
                "/autopilot/events",
                "/strategies/global",
            ):
                resp = client.get(path)
                assert resp.status_code == 200, f"{path} failed with {resp.status_code}"
                assert "text/html" in resp.headers.get("content-type", "")
