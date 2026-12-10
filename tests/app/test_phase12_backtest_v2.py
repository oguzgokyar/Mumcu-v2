"""Faz 12 testleri: Backtest Stüdyosu v2 (trade_uid + AI Dossier, Strateji SL/TP,
Etiket Sekmeleri & Ortak Grafik Gösterge Hattı Paritesi)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.backend.common.types import BacktestRequest, StrategyRiskConfig
from app.backend.engine.backtest import BacktestEngine
from app.backend.engine.chart_overlays import build_strategy_chart_bundle
from app.backend.main import create_app
from app.backend.providers.csv_provider import CsvProvider
from app.backend.providers.historical_archive import HistoricalArchiveStore
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.registry import StrategyRegistry


@pytest.mark.asyncio
async def test_strategy_specific_sl_tp_pips_and_rr_deterministic(temp_db):
    """Stratejiye özel SL/TP (pips ve rr) exact SL/TP mesafesi üretmeli ve karşılaştırmada etiketlenmeli."""
    router = MarketDataRouter()
    reg = StrategyRegistry()
    engine = BacktestEngine(router=router, registry=reg, db=temp_db)

    req = BacktestRequest(
        symbol="EURUSD",
        timeframe="15m",
        timeframe_mode="fixed",
        strategy_ids=["bos_fvg_retest", "ob_liquidity_sweep"],
        strategy_risk={
            "bos_fvg_retest": StrategyRiskConfig(
                sl_mode="pips", sl_value=15.0, tp_mode="pips", tp_value=30.0
            ),
            "ob_liquidity_sweep": StrategyRiskConfig(
                sl_mode="strategy", tp_mode="rr", tp_value=3.5
            ),
        },
        source="csv",
        limit=320,
        initial_balance=50000.0,
        risk_pct=1.0,
        tp_r_multiple=2.0,
    )
    res = await engine.run(req)
    by_id = {r["strategy_id"]: r for r in res["results"]}
    comp_by_id = {c["strategy_id"]: c for c in res["comparison"]}

    assert by_id["bos_fvg_retest"]["sl_tp_label"] == "15p / 30p"
    assert comp_by_id["bos_fvg_retest"]["sl_tp_label"] == "15p / 30p"
    assert by_id["ob_liquidity_sweep"]["sl_tp_label"] == "Yapısal / 3.5R"

    # EURUSD pip_size = 0.0001 -> 15p = 0.0015, 30p = 0.0030
    bos_trades = by_id["bos_fvg_retest"]["trades"]
    assert len(bos_trades) >= 1
    for tr in bos_trades:
        assert tr["trade_uid"] == f"{res['run_id']}:bos_fvg_retest:{tr['id']}"
        assert tr["timeframe"] == "15m"
        assert "mfe_r" in tr and "mae_r" in tr and "hold_bars" in tr
        sl_dist = abs(tr["entry_price"] - tr["stop_loss"])
        tp_dist = abs(tr["take_profit"] - tr["entry_price"])
        assert abs(sl_dist - 0.0015) < 0.00005
        assert abs(tp_dist - 0.0030) < 0.00005

    # Her strateji kendi build_overlays çıktısını taşımalı (bos_fvg -> OB yok; ob_liq -> FVG yok)
    assert by_id["bos_fvg_retest"]["overlays"]["obs"] == []
    assert by_id["ob_liquidity_sweep"]["overlays"]["fvgs"] == []


def test_backtest_tags_annotations_dossier_and_strategy_risk_api(temp_db, sim_clock):
    """API üzerinden backtest koşusu, unik trade_uid AI Dossier, etiket sekmeleri CRUD ve kalıcılık."""
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    with TestClient(app) as client:
        # 1. Strateji varsayılan SL/TP kaydı (Stratejiler sayfası tek kaynak)
        upd = client.put(
            "/api/v1/strategies/bos_fvg_retest/settings",
            json={
                "risk_config": {
                    "sl_mode": "atr",
                    "sl_value": 1.2,
                    "tp_mode": "rr",
                    "tp_value": 2.75,
                }
            },
        )
        assert upd.status_code == 200
        assert upd.json()["strategy"]["risk_config"]["sl_mode"] == "atr"
        assert upd.json()["strategy"]["risk_config"]["tp_value"] == 2.75

        # 2. Backtest koş (strategy_risk boş gönderilse bile DB'deki varsayılan 1.2 ATR / 2.75R geçerli!)
        bt = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "EURUSD",
                "timeframe": "15m",
                "timeframe_mode": "fixed",
                "strategy_ids": ["bos_fvg_retest"],
                "source": "csv",
                "limit": 300,
            },
        )
        assert bt.status_code == 200
        run_data = bt.json()
        run_id = run_data["run_id"]
        strat_res = run_data["results"][0]
        assert strat_res["sl_tp_label"] == "1.2 ATR / 2.75R"
        assert len(strat_res["trades"]) >= 1
        first_trade = strat_res["trades"][0]
        uid = first_trade["trade_uid"]
        assert uid.startswith(f"{run_id}:bos_fvg_retest:")

        # 3. Backtest'e özel etiket sekmesi oluştur & işleme etiket + not kaydet
        t_add = client.post(
            f"/api/v1/backtest/runs/{run_id}/tags",
            json={"name": "Harika Kurulum", "color": "emerald"},
        )
        assert t_add.status_code == 200
        assert any(t["name"] == "Harika Kurulum" for t in t_add.json()["tags"])

        ann = client.put(
            f"/api/v1/backtest/trades/{uid}/annotation",
            json={
                "run_id": run_id,
                "strategy_id": "bos_fvg_retest",
                "trade_id": first_trade["id"],
                "tags": ["Harika Kurulum", "Temiz FVG"],
                "note": "Londra açılışı sonrası net retest",
            },
        )
        assert ann.status_code == 200
        assert set(ann.json()["tags"]) == {"Harika Kurulum", "Temiz FVG"}
        assert ann.json()["note"] == "Londra açılışı sonrası net retest"

        # 4. Koşu yeniden yüklendiğinde run_tags ve işlem etiket/notları kalıcı gelmeli
        reloaded = client.get(f"/api/v1/backtest/runs/{run_id}").json()
        assert len(reloaded["run_tags"]) == 2
        rel_tr = next(t for t in reloaded["results"][0]["trades"] if t["trade_uid"] == uid)
        assert "Harika Kurulum" in rel_tr["tags"]
        assert rel_tr["note"] == "Londra açılışı sonrası net retest"

        # 5. Unik trade_uid ile AI analiz paketi (Dossier + Türkçe prompt) çek
        dos_r = client.get(f"/api/v1/backtest/trades/{uid}/dossier")
        assert dos_r.status_code == 200
        dos = dos_r.json()
        assert dos["dossier"]["trade_uid"] == uid
        assert dos["dossier"]["sl_tp_policy"] == "1.2 ATR / 2.75R"
        assert "Harika Kurulum" in dos["dossier"]["tags"]
        assert len(dos["dossier"]["ohlcv_window"]) >= 5
        assert f"`{uid}`" in dos["ai_prompt"]
        assert "MFE / MAE" in dos["ai_prompt"]

        # 6. Etiket sekmesi silindiğinde ilişkili işlemlerden de temizlenmeli
        t_del = client.delete(f"/api/v1/backtest/runs/{run_id}/tags/Harika Kurulum")
        assert t_del.status_code == 200
        reloaded2 = client.get(f"/api/v1/backtest/runs/{run_id}").json()
        rel_tr2 = next(t for t in reloaded2["results"][0]["trades"] if t["trade_uid"] == uid)
        assert "Harika Kurulum" not in rel_tr2["tags"]
        assert "Temiz FVG" in rel_tr2["tags"]


@pytest.mark.asyncio
async def test_shared_chart_bundle_parity_and_causal_entry_cutoff():
    """Canlı Kokpit ve Backtest bars-window aynı build_strategy_chart_bundle hattından
    birebir aynı layers_meta şemasını üretmeli ve cutoff_time geleceğe bakmamalıdır."""
    bars = await CsvProvider().fetch_bars("EURUSD", timeframe="15m", limit=280)
    reg = StrategyRegistry()
    strat = reg.get("bos_fvg_retest")
    assert strat is not None

    cutoff_bar = bars[180]
    cutoff_ts = int(cutoff_bar.timestamp.timestamp())
    vis_start_ts = int(bars[100].timestamp.timestamp())

    _, ov_live = build_strategy_chart_bundle(
        strat,
        symbol="EURUSD",
        timeframe="15m",
        bars=bars[:181],
        params={"swing_length": 7},
    )
    _, ov_hist = build_strategy_chart_bundle(
        strat,
        symbol="EURUSD",
        timeframe="15m",
        bars=bars,
        params={"swing_length": 7},
        cutoff_time=cutoff_ts,
        visible_start_time=vis_start_ts,
    )

    assert [m["key"] for m in ov_live["layers_meta"]] == [m["key"] for m in ov_hist["layers_meta"]]
    assert [m["key"] for m in ov_hist["layers_meta"]] == ["bos", "fvg", "swings"]
    assert ov_hist["obs"] == []
    assert ov_hist["liquidity"] == []
    # Causal kontrol: hiçbir BOS kırılımı cutoff_ts sonrasından gelmemeli
    for b in ov_hist["bos_choch"]:
        assert b["end_time"] <= cutoff_ts
