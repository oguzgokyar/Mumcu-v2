"""Faz 9 testleri: Strateji Merkezi, Tek Kaynaklı Varsayılanlar ve Özel Strateji Ekleme/Silme."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.backend.common.types import BacktestRequest
from app.backend.engine.backtest import BacktestEngine
from app.backend.engine.settings_service import StrategySettingsService
from app.backend.main import create_app
from app.backend.providers.router import MarketDataRouter
from app.backend.strategies.registry import STRATEGY_TEMPLATES, StrategyRegistry


def test_custom_strategy_validate_save_and_delete_isolated(tmp_path):
    # Geçici dizinde izole registry (canlı strategies/ klasörüne dokunmaz!)
    reg = StrategyRegistry(strategies_dir=tmp_path)
    assert reg.ids() == []

    # 1. Hatalı syntax reddedilmeli
    try:
        reg.validate_custom_source("def broken(:\n  pass")
        assert False, "Syntax hatası yakalanmalıydı"
    except ValueError as exc:
        assert "sözdizimi" in str(exc).lower()

    # 2. Geçerli şablon dry-run ve kaydetme başarılı olmalı
    sample_code = STRATEGY_TEMPLATES[0]["code"]
    val = reg.validate_custom_source(sample_code)
    assert val["ok"] is True
    assert val["metadata"]["id"] == "custom_momentum_demo"

    saved = reg.save_custom_strategy(sample_code)
    assert saved["ok"] is True
    assert "custom_momentum_demo" in reg.ids()
    assert reg.get_entry("custom_momentum_demo").is_builtin is False

    # 3. Silme başarılı olmalı
    deleted = reg.delete_custom_strategy("custom_momentum_demo")
    assert deleted["ok"] is True
    assert "custom_momentum_demo" not in reg.ids()


def test_builtin_cannot_be_deleted_and_single_source_propagation(temp_db, sim_clock):
    app = create_app(db=temp_db, clock=sim_clock, enable_background=False)
    with TestClient(app) as client:
        # 1. Yerleşik strateji silinememeli (400)
        del_r = client.delete("/api/v1/strategies/custom/bos_fvg_retest")
        assert del_r.status_code == 400

        # 2. Varsayılan parametre + varsayılan zaman dilimi güncelle
        upd = client.put(
            "/api/v1/strategies/bos_fvg_retest/settings",
            json={
                "enabled": True,
                "autopilot_enabled": False,
                "default_timeframe": "4h",
                "params": {"swing_length": 9},
            },
        )
        assert upd.status_code == 200
        s = upd.json()["strategy"]
        assert s["default_timeframe"] == "4h"
        assert s["recommended_timeframe"] == "4h"
        assert s["current_params"]["swing_length"] == 9
        assert s["autopilot_enabled"] is False

        # 3. Backtest boş strategy_params ile koşulduğunda DB'deki swing_length=9 kullanılmalı!
        bt = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "EURUSD",
                "timeframe": "15m",
                "strategy_ids": ["bos_fvg_retest"],
                "source": "csv",
                "limit": 140,
            },
        )
        assert bt.status_code == 200
        assert bt.json()["results"][0]["params"]["swing_length"] == 9

        # 4. Global ayarlar (tarama periyodu + kalkanlar + komisyon) kaydı ve yansıması
        g_res = client.put(
            "/api/v1/settings/global",
            json={
                "scan_timeframe_mode": "fixed",
                "scan_timeframe": "1h",
                "scan_interval_sec": 45,
                "initial_balance": 75000.0,
                "risk_pct": 1.5,
                "tp_r_multiple": 2.5,
                "commission_bps": 0.25,
                "max_open_positions": 4,
                "daily_drawdown_limit_pct": 2.5,
                "min_signal_score": 75,
                "include_open_stop_risk": True,
                "use_dynamic_spread": True,
                "killzone_only": True,
                "shields": {
                    "calendar_guard_enabled": True,
                    "news_guard_enabled": False,
                    "news_before_min": 30,
                    "news_after_min": 10,
                    "reentry_cooldown_min": 25.0,
                    "max_feed_drift_atr": 0.3,
                    "zone_reuse_ttl_hours": 72,
                },
            },
        )
        assert g_res.status_code == 200
        g_body = g_res.json()
        assert g_body["settings"]["scan_interval_sec"] == 45
        assert g_body["summary"]["scan_interval_sec"] == 45
        assert g_body["summary"]["scan_timeframe"] == "1h"
        assert g_body["summary"]["shields"]["news_guard_enabled"] is False
        assert g_body["summary"]["shields"]["reentry_cooldown_min"] == 25.0

        # 5. Fabrika varsayılanlarına sıfırlama
        rst = client.post("/api/v1/strategies/bos_fvg_retest/reset-defaults")
        assert rst.status_code == 200
        assert rst.json()["strategy"]["current_params"]["swing_length"] == 5
        assert rst.json()["strategy"]["default_timeframe"] == "15m"
