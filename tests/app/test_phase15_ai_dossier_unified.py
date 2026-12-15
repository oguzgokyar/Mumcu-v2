"""Faz 15 testleri: Tek kaynaklı AI Analiz Paketi (Backtest + Sinyaller tüm yaşam döngüleri)
ve duruma özel nihai analiz yönlendirmeleri."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.backend.common.types import Direction, OHLCVBar, SignalRecord, TradeRecord
from app.backend.main import create_app


def _make_trend_bars(symbol: str, timeframe: str, start: datetime, count: int = 260) -> list[OHLCVBar]:
    step = timedelta(minutes=15) if timeframe == "15m" else timedelta(hours=1)
    bars: list[OHLCVBar] = []
    px = 2400.0
    for i in range(count):
        wave = ((i % 16) - 8) * 0.65
        o = px
        c = round(px + wave * 0.35 + (0.5 if i % 2 == 0 else -0.35), 2)
        h = round(max(o, c) + 2.4, 2)
        l = round(min(o, c) - 2.2, 2)
        bars.append(
            OHLCVBar(
                symbol=symbol,
                timeframe=timeframe,
                timestamp=start + step * i,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=120.0 + i,
                is_open=False,
            )
        )
        px = c
    return bars


def test_unified_signal_dossier_all_lifecycle_modes(temp_db, sim_clock, monkeypatch):
    """Sinyaller sayfasındaki 4 yaşam döngüsü (etkin işlem, geçmiş işlem, etkin sinyal, geçmiş sinyal)
    tek kaynaklı ai_dossier.py üzerinden tutarlı şema ve duruma özel yönlendirmeler üretmeli."""
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    ctx = app.state.ctx

    base_dt = datetime(2026, 6, 12, 6, 0, tzinfo=timezone.utc)
    synthetic = _make_trend_bars("XAUUSD", "15m", base_dt, count=260)

    async def _fake_get_bars(symbol, timeframe="15m", limit=300, closed_only=False, **kwargs):
        return synthetic[-limit:], "biquote_rest"

    async def _fake_load_bars(symbol, timeframe="15m", **kwargs):
        return synthetic, {"source": "archive"}

    monkeypatch.setattr(ctx.router, "get_bars", _fake_get_bars)
    monkeypatch.setattr(ctx.router.archive, "load_bars", _fake_load_bars)

    # 1. Geçmiş (kapanmış) paper işlem
    entry_dt = synthetic[180].timestamp + timedelta(seconds=20)
    exit_dt = synthetic[192].timestamp
    sig_closed = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-DOS-CLOSED1",
            symbol="XAUUSD",
            strategy_id="bos_fvg_retest",
            strategy_name="BOS/CHoCH + FVG Retest",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2405.0,
            stop_loss=2399.0,
            take_profit_1=2417.0,
            take_profit_2=2429.0,
            score=85,
            reason="Bullish BOS + FVG retest onayı",
            created_at=entry_dt,
            expires_at=entry_dt + timedelta(minutes=30),
            zone_key="XAUUSD|bos_fvg_retest|BUY|d1",
            checklist=[
                {"step": "Yapı Kırılımı (BOS)", "ok": True, "detail": "Yukarı kırılım onaylandı"},
                {"step": "FVG Retest", "ok": True, "detail": "Fiyat FVG içine dokundu"},
            ],
        )
    )
    tr_closed = temp_db.create_trade(
        TradeRecord(
            signal_uid=sig_closed.signal_uid,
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
    temp_db.close_trade(
        trade_id=tr_closed.id,
        exit_price=2417.0,
        pnl=600.0,
        exit_reason="TP1_HIT",
        exit_time=exit_dt,
    )

    # 2. Etkin (açık) paper işlem
    open_dt = synthetic[244].timestamp
    sig_open = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-DOS-OPEN02",
            symbol="XAUUSD",
            strategy_id="ob_liquidity_sweep",
            strategy_name="Order Block + Liquidity",
            timeframe="15m",
            direction=Direction.SELL,
            entry_price=2414.0,
            stop_loss=2420.0,
            take_profit_1=2402.0,
            take_profit_2=2396.0,
            score=81,
            reason="Bearish OB + likidite süpürmesi",
            created_at=open_dt,
            expires_at=open_dt + timedelta(minutes=30),
            zone_key="XAUUSD|ob_liquidity_sweep|SELL|d2",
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
            entry_price=2414.0,
            stop_loss=2420.0,
            take_profit=2402.0,
            lot_size=0.4,
            entry_time=open_dt,
        )
    )

    # 3. Etkin (ACTIVE) sinyal (henüz emir açılmamış)
    act_dt = synthetic[250].timestamp
    sig_active = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-DOS-ACTIVE3",
            symbol="XAUUSD",
            strategy_id="sweep_choch_reversal",
            strategy_name="Sweep + CHoCH Reversal",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2408.0,
            stop_loss=2402.0,
            take_profit_1=2420.0,
            take_profit_2=2426.0,
            score=78,
            reason="Aktif likidite süpürmesi + CHoCH",
            created_at=act_dt,
            expires_at=act_dt + timedelta(minutes=45),
            zone_key="XAUUSD|sweep_choch_reversal|BUY|d3",
            checklist=[
                {"step": "Sweep", "ok": True, "detail": "Dip likiditesi alındı"},
            ],
        )
    )

    # 4. Geçmiş (EXPIRED) sinyal
    exp_dt = synthetic[160].timestamp
    sig_exp = temp_db.record_signal(
        SignalRecord(
            signal_uid="SIG-DOS-EXP004",
            symbol="XAUUSD",
            strategy_id="sweep_choch_reversal",
            strategy_name="Sweep + CHoCH Reversal",
            timeframe="15m",
            direction=Direction.BUY,
            entry_price=2401.0,
            stop_loss=2395.0,
            take_profit_1=2413.0,
            take_profit_2=2420.0,
            score=73,
            reason="Süresi dolan sweep + CHoCH kurulumu",
            created_at=exp_dt,
            expires_at=synthetic[165].timestamp,
            zone_key="XAUUSD|sweep_choch_reversal|BUY|d4",
        )
    )
    temp_db.update_signal_status(sig_exp.id, "EXPIRED", invalidation_reason="TTL_EXPIRED")

    with TestClient(app) as client:
        # A) Etkin (açık) işlem dossier
        r_pos = client.get(f"/api/v1/signals/dossier?kind=position&ref={tr_open.id}")
        assert r_pos.status_code == 200
        d_pos = r_pos.json()
        assert d_pos["source_type"] == "signals"
        assert d_pos["analysis_mode"] == "live_position"
        assert d_pos["is_live"] is True
        assert d_pos["dossier"]["lifecycle_badge"] == "ETKİN İŞLEM"
        assert d_pos["dossier"]["trade"]["mfe_r"] is not None
        assert d_pos["dossier"]["trade"]["mae_r"] is not None
        assert len(d_pos["dossier"]["ohlcv_window"]) >= 5
        assert "Pozisyon Yönetimi" in d_pos["ai_prompt"]
        assert "başabaşa (BE)" in d_pos["ai_prompt"]
        assert "AÇIK POZİSYON" in d_pos["ai_prompt"]

        # B) Geçmiş (kapanmış) işlem dossier
        r_tr = client.get(f"/api/v1/signals/dossier?kind=trade&ref={tr_closed.id}")
        assert r_tr.status_code == 200
        d_tr = r_tr.json()
        assert d_tr["analysis_mode"] == "closed_trade"
        assert d_tr["is_live"] is False
        assert d_tr["dossier"]["lifecycle_badge"] == "GEÇMİŞ İŞLEM"
        assert d_tr["dossier"]["trade"]["pnl"] == 600.0
        assert d_tr["dossier"]["trade"]["mfe_r"] is not None
        assert len(d_tr["dossier"]["anatomy"]["checklist"]) == 2
        assert "TP1 Hedefine Ulaştı" in d_tr["ai_prompt"]
        assert "Canlı/paper yürütme ve strateji kuralı" in d_tr["ai_prompt"]

        # C) Kapalı işlem için `kind=position` istense bile zarifçe `closed_trade` dönmeli
        r_graceful = client.get(f"/api/v1/signals/dossier?kind=position&ref={tr_closed.id}")
        assert r_graceful.status_code == 200
        assert r_graceful.json()["analysis_mode"] == "closed_trade"
        assert r_graceful.json()["is_live"] is False

        # D) Etkin (ACTIVE) sinyal dossier
        r_act = client.get(f"/api/v1/signals/dossier?kind=signal&ref={sig_active.signal_uid}")
        assert r_act.status_code == 200
        d_act = r_act.json()
        assert d_act["analysis_mode"] == "active_signal"
        assert d_act["is_live"] is True
        assert d_act["dossier"]["lifecycle_badge"] == "ETKİN SİNYAL"
        assert "Giriş Değerlendirmesi" in d_act["ai_prompt"]
        assert "pas geçmek mi" in d_act["ai_prompt"]
        assert f"`{sig_active.signal_uid}`" in d_act["ai_prompt"]

        # E) Geçmiş (EXPIRED) sinyal dossier
        r_exp = client.get(f"/api/v1/signals/dossier?kind=signal&ref={sig_exp.signal_uid}")
        assert r_exp.status_code == 200
        d_exp = r_exp.json()
        assert d_exp["analysis_mode"] == "historical_signal"
        assert d_exp["is_live"] is False
        assert d_exp["dossier"]["lifecycle_badge"] == "GEÇMİŞ SİNYAL"
        assert "Sinyal Geçerlilik Süresi Doldu" in d_exp["ai_prompt"]
        assert "kaçırılan fırsat mıydı" in d_exp["ai_prompt"]

        # F) Bulunmayan kayıt -> 404
        r_404 = client.get("/api/v1/signals/dossier?kind=signal&ref=SIG-YOK-9999")
        assert r_404.status_code == 404
