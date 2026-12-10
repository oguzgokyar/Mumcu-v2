"""Merkezi Ayar ve Strateji Varsayılanları Servisi (Single Source of Truth).

Tüm modüller (Canlı Takip, Çoklu Tarayıcı, Paper Otopilot, Backtest ve Arka Plan Döngüsü)
strateji varsayılan parametrelerini, varsayılan saat grafiklerini, aktif/pasif durumlarını,
otopilot tarama periyodunu ve kalkan ayarlarını bu tek servisten okur.
"""

from __future__ import annotations

from typing import Any

from app.backend.common.types import (
    AutopilotConfig,
    GlobalSettings,
    ShieldConfig,
    StrategyRiskConfig,
    StrategySettingUpdate,
)
from app.backend.engine.news_calendar import EconomicCalendarService
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry


class StrategySettingsService:
    def __init__(
        self,
        db: DatabaseManager,
        registry: StrategyRegistry,
        news_guard: EconomicCalendarService | None = None,
    ) -> None:
        self.db = db
        self.registry = registry
        self.news_guard = news_guard

    # ---------- Global Ayarlar (Otopilot Tarama, Risk, Backtest, Kalkanlar) ----------

    def get_global_settings(self) -> GlobalSettings:
        raw = self.db.get_kv("global_settings", None)
        if isinstance(raw, dict):
            settings = GlobalSettings.model_validate(raw)
        else:
            # Eski autopilot_config ve shield_config kayıtlarından tek seferlik geçiş
            ap_raw = self.db.get_kv("autopilot_config", {}) or {}
            sh_raw = self.db.get_kv("shield_config", {}) or {}
            merged = {
                **{k: v for k, v in ap_raw.items() if k in GlobalSettings.model_fields},
                "shields": sh_raw if isinstance(sh_raw, dict) else {},
            }
            settings = GlobalSettings.model_validate(merged)
        if self.news_guard is not None:
            self.news_guard.enabled = settings.shields.news_guard_enabled
        return settings

    def save_global_settings(self, settings: GlobalSettings) -> GlobalSettings:
        self.db.set_kv("global_settings", settings.model_dump())

        # Geriye dönük uyumluluk: autopilot_config & shield_config KV anahtarlarını senkron tut
        ap_raw = self.db.get_kv("autopilot_config", {}) or {}
        ap_enabled = bool(ap_raw.get("enabled", False)) if isinstance(ap_raw, dict) else False
        ap_cfg = AutopilotConfig(
            enabled=ap_enabled,
            initial_balance=settings.initial_balance,
            risk_pct=settings.risk_pct,
            max_open_positions=settings.max_open_positions,
            daily_drawdown_limit_pct=settings.daily_drawdown_limit_pct,
            min_signal_score=settings.min_signal_score,
            tp_r_multiple=settings.tp_r_multiple,
            include_open_stop_risk=settings.include_open_stop_risk,
            scan_timeframe_mode=settings.scan_timeframe_mode,
            scan_timeframe=settings.scan_timeframe,
            scan_interval_sec=settings.scan_interval_sec,
            enabled_strategies=self.get_active_strategy_ids(for_autopilot=True),
        )
        self.db.set_kv("autopilot_config", ap_cfg.model_dump())
        self.db.set_kv("shield_config", settings.shields.model_dump())

        if self.news_guard is not None:
            self.news_guard.enabled = settings.shields.news_guard_enabled
        return settings

    def save_shields_only(self, shields: ShieldConfig) -> GlobalSettings:
        current = self.get_global_settings()
        current.shields = shields
        return self.save_global_settings(current)

    # ---------- Strateji Bazlı Varsayılanlar ----------

    def _raw_strategy_settings(self) -> dict[str, dict[str, Any]]:
        raw = self.db.get_kv("strategy_settings", {})
        return raw if isinstance(raw, dict) else {}

    def _raw_legacy_params(self) -> dict[str, dict[str, Any]]:
        raw = self.db.get_kv("strategy_params", {})
        return raw if isinstance(raw, dict) else {}

    def get_strategy_override(self, strategy_id: str) -> dict[str, Any]:
        all_s = self._raw_strategy_settings()
        entry = all_s.get(strategy_id) or {}
        legacy_p = self._raw_legacy_params().get(strategy_id) or {}
        params = entry.get("params") if isinstance(entry.get("params"), dict) else legacy_p
        return {
            "enabled": bool(entry.get("enabled", True)),
            "autopilot_enabled": bool(entry.get("autopilot_enabled", True)),
            "default_timeframe": entry.get("default_timeframe"),
            "params": dict(params or {}),
            "risk_config": entry.get("risk_config") if isinstance(entry.get("risk_config"), dict) else None,
        }

    def get_effective_risk_config(
        self,
        strategy_id: str,
        override_risk: StrategyRiskConfig | dict[str, Any] | None = None,
    ) -> StrategyRiskConfig:
        """Fabrika varsayılanı < DB kayıtlı varsayılan < anlık backtest override sırasıyla SL/TP politikası."""
        saved_raw = self.get_strategy_override(strategy_id).get("risk_config")
        base = StrategyRiskConfig.model_validate(saved_raw) if isinstance(saved_raw, dict) else StrategyRiskConfig()
        if override_risk is None:
            return base
        if isinstance(override_risk, StrategyRiskConfig):
            return override_risk
        return StrategyRiskConfig.model_validate(override_risk)

    def get_effective_params(
        self,
        strategy_id: str,
        override_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Fabrika varsayılanı < DB kayıtlı varsayılan < anlık istek parametresi sırasıyla birleştirir."""
        strat = self.registry.get(strategy_id)
        if strat is None:
            return dict(override_params or {})
        factory = strat.params_model().model_dump()
        saved = self.get_strategy_override(strategy_id)["params"]
        merged = {**factory, **saved, **(override_params or {})}
        try:
            return strat.parse_params(merged).model_dump()
        except Exception:
            return factory

    def get_all_effective_params(self) -> dict[str, dict[str, Any]]:
        return {sid: self.get_effective_params(sid) for sid in self.registry.ids()}

    def get_effective_timeframe(self, strategy_id: str) -> str:
        strat = self.registry.get(strategy_id)
        ov = self.get_strategy_override(strategy_id)
        if ov.get("default_timeframe"):
            return str(ov["default_timeframe"])
        return strat.recommended_timeframe if strat else "15m"

    def get_active_strategy_ids(self, for_autopilot: bool = False) -> list[str]:
        out: list[str] = []
        for sid in self.registry.ids():
            ov = self.get_strategy_override(sid)
            if not ov["enabled"]:
                continue
            if for_autopilot and not ov["autopilot_enabled"]:
                continue
            out.append(sid)
        return out

    def update_strategy_settings(
        self,
        strategy_id: str,
        update: StrategySettingUpdate,
    ) -> dict[str, Any]:
        strat = self.registry.get(strategy_id)
        if strat is None:
            raise KeyError(f"Strateji bulunamadı: {strategy_id}")

        all_s = self._raw_strategy_settings()
        current = self.get_strategy_override(strategy_id)

        if update.enabled is not None:
            current["enabled"] = bool(update.enabled)
        if update.autopilot_enabled is not None:
            current["autopilot_enabled"] = bool(update.autopilot_enabled)
        if update.default_timeframe is not None:
            tf = update.default_timeframe.strip().lower()
            if tf not in ("1m", "5m", "15m", "30m", "1h", "4h", "1d"):
                raise ValueError(f"Geçersiz zaman dilimi: {tf}")
            current["default_timeframe"] = tf
        if update.params is not None:
            validated = strat.parse_params(update.params).model_dump()
            current["params"] = validated
            # Geriye dönük uyumluluk: strategy_params KV anahtarını da güncelle
            legacy = self._raw_legacy_params()
            legacy[strategy_id] = validated
            self.db.set_kv("strategy_params", legacy)
        if update.risk_config is not None:
            current["risk_config"] = update.risk_config.model_dump()

        all_s[strategy_id] = current
        self.db.set_kv("strategy_settings", all_s)

        # Otopilot aktif strateji listesini senkron tut
        ap_raw = self.db.get_kv("autopilot_config", {}) or {}
        if isinstance(ap_raw, dict):
            ap_raw["enabled_strategies"] = self.get_active_strategy_ids(for_autopilot=True)
            self.db.set_kv("autopilot_config", ap_raw)

        return self.get_enriched_strategy(strategy_id)

    def reset_strategy_defaults(self, strategy_id: str) -> dict[str, Any]:
        strat = self.registry.get(strategy_id)
        if strat is None:
            raise KeyError(f"Strateji bulunamadı: {strategy_id}")
        all_s = self._raw_strategy_settings()
        all_s[strategy_id] = {
            "enabled": True,
            "autopilot_enabled": True,
            "default_timeframe": None,
            "params": {},
            "risk_config": None,
        }
        self.db.set_kv("strategy_settings", all_s)
        legacy = self._raw_legacy_params()
        legacy.pop(strategy_id, None)
        self.db.set_kv("strategy_params", legacy)
        return self.get_enriched_strategy(strategy_id)

    def remove_strategy_settings(self, strategy_id: str) -> None:
        all_s = self._raw_strategy_settings()
        all_s.pop(strategy_id, None)
        self.db.set_kv("strategy_settings", all_s)
        legacy = self._raw_legacy_params()
        legacy.pop(strategy_id, None)
        self.db.set_kv("strategy_params", legacy)

    def get_enriched_strategy(self, strategy_id: str) -> dict[str, Any]:
        entry = self.registry.get_entry(strategy_id)
        if entry is None:
            raise KeyError(f"Strateji bulunamadı: {strategy_id}")
        meta = entry.instance.metadata()
        ov = self.get_strategy_override(strategy_id)
        effective_tf = ov["default_timeframe"] or meta["recommended_timeframe"]
        effective_params = self.get_effective_params(strategy_id)
        effective_risk = self.get_effective_risk_config(strategy_id)
        has_custom_risk = bool(ov.get("risk_config")) and (
            effective_risk.sl_mode != "strategy"
            or effective_risk.tp_mode != "rr"
            or effective_risk.sl_value is not None
            or effective_risk.tp_value is not None
        )
        return {
            **meta,
            "is_builtin": entry.is_builtin,
            "file_name": entry.file_path.name,
            "enabled": ov["enabled"],
            "autopilot_enabled": ov["autopilot_enabled"],
            "factory_timeframe": meta["recommended_timeframe"],
            "recommended_timeframe": effective_tf,
            "default_timeframe": effective_tf,
            "current_params": effective_params,
            "risk_config": effective_risk.model_dump(),
            "has_custom_defaults": bool(ov["params"]) or bool(ov["default_timeframe"]) or has_custom_risk,
        }

    def list_enriched_strategies(self, include_disabled: bool = True) -> list[dict[str, Any]]:
        items = [self.get_enriched_strategy(sid) for sid in self.registry.ids()]
        if not include_disabled:
            items = [i for i in items if i["enabled"]]
        return items
