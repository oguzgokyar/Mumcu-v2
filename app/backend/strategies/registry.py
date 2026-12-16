"""Otomatik Strateji Keşfi ve Modüler Plugin Yönetimi (StrategyRegistry).

- app/backend/strategies/ klasöründeki tüm BaseStrategy alt sınıflarını otomatik yükler.
- Yerleşik (built-in) ve kullanıcının arayüzden eklediği özel (custom_*.py) stratejileri ayırır.
- Yeni özel strateji eklenmeden önce AST + sentetik mumlarla dry-run doğrulaması yapar.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import logging
import os
import pkgutil
import re
import sys
import types
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.backend.common.types import OHLCVBar, StrategyDecision
from app.backend.strategies.base import BaseStrategy, StrategyContext

logger = logging.getLogger(__name__)

_SKIP_MODULES = {"base", "registry", "__init__"}
_BUILTIN_MODULES = {
    "bos_fvg_retest",
    "ob_liquidity",
    "sweep_choch",
    "sweep_cisd_retest",
    "rsi2_ma200",
    "smc_full_suite",
}
_VALID_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,48}$")


@dataclass
class StrategyEntry:
    instance: BaseStrategy
    module_name: str
    file_path: Path
    is_builtin: bool


def _make_synthetic_bars(count: int = 230) -> list[OHLCVBar]:
    """Dry-run doğrulaması için 230 adet gerçekçi kapanmış sentetik mum üretir."""
    base = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
    bars: list[OHLCVBar] = []
    price = 2500.0
    for i in range(count):
        wave = ((i % 24) - 12) * 0.85
        o = price
        c = price + wave * 0.35 + (0.4 if i % 3 == 0 else -0.25)
        h = max(o, c) + 2.5
        l = min(o, c) - 2.4
        bars.append(
            OHLCVBar(
                symbol="XAUUSD",
                timeframe="1h",
                timestamp=base + timedelta(hours=i),
                open=round(o, 2),
                high=round(h, 2),
                low=round(l, 2),
                close=round(c, 2),
                volume=120.0 + (i % 40) * 3.0,
                is_open=False,
            )
        )
        price = c
    return bars


STRATEGY_TEMPLATES: list[dict[str, str]] = [
    {
        "id": "blank",
        "name": "Boş Strateji Şablonu",
        "description": "Minimum BaseStrategy iskeleti — sıfırdan kendi kurallarınızı yazmak için.",
        "code": '''"""Özel SMC / Kantitatif Strateji."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.backend.common.types import Direction, StrategyDecision
from app.backend.engine.smc_causal import calculate_atr
from app.backend.strategies.base import BaseStrategy, StrategyContext


class CustomMomentumParams(BaseModel):
    lookback: int = Field(default=14, ge=3, le=100, title="Bakış Penceresi")
    sl_atr_mult: float = Field(default=1.5, ge=0.5, le=5.0, title="SL (ATR)")


class CustomMomentumStrategy(BaseStrategy):
    id = "custom_momentum_demo"
    name = "Özel Momentum Kırılımı"
    description = "Son N mumun zirvesini kapanışla kırdığında BUY sinyali üreten örnek özel strateji."
    category = "Özel"
    recommended_timeframe = "1h"
    recommended_timeframes = ["1h", "4h", "15m"]
    required_indicators = ["atr_14"]
    params_model = CustomMomentumParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p = self.parse_params(ctx.params)
        bars = ctx.bars
        if len(bars) < p.lookback + 15:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                stage_code="NO_DATA",
                reason="Yetersiz mum verisi",
            )

        atr_now = calculate_atr(bars, 14)[-1]
        prev_high = max(b.high for b in bars[-p.lookback - 1 : -1])
        last = bars[-1]
        live = ctx.live_price if ctx.live_price > 0 else last.close

        if last.close > prev_high and atr_now > 0:
            sl = live - p.sl_atr_mult * atr_now
            risk = abs(live - sl)
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                setup=Direction.BUY,
                score=82,
                stage_code="READY",
                reason=f"Son {p.lookback} mum zirvesi ({prev_high:.5g}) yukarı kırıldı",
                entry_price=live,
                stop_loss=sl,
                take_profit_1=live + risk * ctx.tp_r_multiple,
                take_profit_2=live + risk * max(4.0, ctx.tp_r_multiple * 2.0),
                atr14=atr_now,
                bar_time=last.timestamp,
                zone_key=f"{ctx.symbol}|{self.id}|BUY|{int(last.timestamp.timestamp())}",
                checklist=[
                    {"step": f"{p.lookback} Mum Zirve Kırılımı", "ok": True, "detail": f"Kapanış > {prev_high:.5g}"}
                ],
            )

        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=Direction.NONE,
            score=25,
            stage_code="NO_ZONE",
            reason=f"Kırılım bekleniyor (hedef > {prev_high:.5g})",
            atr14=atr_now,
            bar_time=last.timestamp,
            checklist=[
                {"step": f"{p.lookback} Mum Zirve Kırılımı", "ok": False, "detail": f"Son kapanış {last.close:.5g}"}
            ],
        )
''',
    },
    {
        "id": "smc_fvg_variant",
        "name": "SMC FVG + Trend Şablonu",
        "description": "smartmoneyconcepts FVG katmanını ve kapanmış mum kurallarını kullanan başlangıç şablonu.",
        "code": '''"""Özel SMC FVG Trend Stratejisi."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.backend.common.types import Direction, StrategyDecision
from app.backend.engine.smc_causal import compute_smc_overlays
from app.backend.strategies.base import BaseStrategy, StrategyContext


class CustomFvgParams(BaseModel):
    swing_length: int = Field(default=5, ge=2, le=20, title="Swing Uzunluğu")
    sl_buffer_atr: float = Field(default=0.4, ge=0.1, le=2.0, title="SL Tamponu (ATR)")


class CustomFvgTrendStrategy(BaseStrategy):
    id = "custom_fvg_trend"
    name = "Özel FVG Tepki"
    description = "Taze FVG bölgesine geri çekilmede yapısal SL ile işlem açan özel SMC şablonu."
    category = "Özel SMC"
    recommended_timeframe = "15m"
    recommended_timeframes = ["15m", "1h"]
    required_indicators = ["fvg", "swing_highs_lows"]
    params_model = CustomFvgParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        p = self.parse_params(ctx.params)
        bars = ctx.bars
        if len(bars) < 50:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                stage_code="NO_DATA",
                reason="Yetersiz mum",
            )

        bundle = compute_smc_overlays(bars, swing_length=p.swing_length)
        atr_now = float(bundle["atr"][-1]) if bundle["atr"] else 0.0
        live = ctx.live_price if ctx.live_price > 0 else bars[-1].close
        active_fvgs = [f for f in (bundle.get("all_fvgs") or []) if not f["mitigated"]]

        if not active_fvgs or atr_now <= 0:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=15,
                stage_code="NO_ZONE",
                reason="Aktif taze FVG yok",
                atr14=atr_now,
                bar_time=bars[-1].timestamp,
            )

        fvg = active_fvgs[-1]
        in_zone = fvg["bottom"] <= live <= fvg["top"]
        direction = Direction.BUY if fvg["direction"] == "bullish" else Direction.SELL
        if not in_zone:
            return StrategyDecision(
                strategy_id=self.id,
                strategy_name=self.name,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                score=45,
                stage_code="WAIT_ZONE",
                reason=f"FVG retest bekleniyor ({fvg['bottom']:.5g}-{fvg['top']:.5g})",
                zone_top=fvg["top"],
                zone_bottom=fvg["bottom"],
                atr14=atr_now,
                bar_time=bars[-1].timestamp,
            )

        sl = (fvg["bottom"] - p.sl_buffer_atr * atr_now) if direction == Direction.BUY else (fvg["top"] + p.sl_buffer_atr * atr_now)
        risk = abs(live - sl)
        sign = 1.0 if direction == Direction.BUY else -1.0
        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=direction,
            score=80,
            stage_code="READY",
            reason=f"Taze {fvg['label']} bölgesinde retest",
            entry_price=live,
            stop_loss=sl,
            take_profit_1=live + sign * risk * ctx.tp_r_multiple,
            take_profit_2=live + sign * risk * max(4.0, ctx.tp_r_multiple * 2.0),
            zone_top=fvg["top"],
            zone_bottom=fvg["bottom"],
            zone_key=f"{ctx.symbol}|{self.id}|{direction.value}|{fvg['start_time']}",
            atr14=atr_now,
            bar_time=bars[-1].timestamp,
        )
''',
    },
]


class StrategyRegistry:
    def __init__(
        self,
        strategies_dir: Path | None = None,
        custom_strategies_dir: Path | None = None,
    ) -> None:
        self.strategies_dir = strategies_dir or Path(__file__).resolve().parent
        if custom_strategies_dir is not None:
            self.custom_strategies_dir: Path | None = Path(custom_strategies_dir)
        elif strategies_dir is None:
            env_custom = (os.getenv("SMC_CUSTOM_STRATEGIES_DIR") or "").strip()
            self.custom_strategies_dir = Path(env_custom) if env_custom else None
        else:
            self.custom_strategies_dir = None
        self._entries: dict[str, StrategyEntry] = {}
        self.discover()

    def _register_module_strategies(
        self,
        module: types.ModuleType,
        mod_name: str,
        file_path: Path,
        is_builtin: bool,
        discovered: dict[str, StrategyEntry],
    ) -> None:
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if (
                issubclass(obj, BaseStrategy)
                and obj is not BaseStrategy
                and getattr(obj, "id", "")
                and obj.__module__ == module.__name__
            ):
                instance = obj()
                existing = discovered.get(instance.id)
                if existing is not None and existing.is_builtin and not is_builtin:
                    logger.warning(
                        "Özel strateji yerleşik kimliği ezemez (%s -> %s)",
                        instance.id,
                        file_path.name,
                    )
                    continue
                discovered[instance.id] = StrategyEntry(
                    instance=instance,
                    module_name=mod_name,
                    file_path=file_path,
                    is_builtin=is_builtin,
                )

    def discover(self) -> dict[str, BaseStrategy]:
        discovered: dict[str, StrategyEntry] = {}
        default_dir = Path(__file__).resolve().parent
        is_default_pkg = self.strategies_dir.resolve() == default_dir.resolve()

        for module_info in pkgutil.iter_modules([str(self.strategies_dir)]):
            mod_name = module_info.name
            if mod_name.startswith("_") or mod_name in _SKIP_MODULES:
                continue
            file_path = self.strategies_dir / f"{mod_name}.py"
            if not file_path.exists():
                continue

            try:
                if is_default_pkg:
                    full_name = f"app.backend.strategies.{mod_name}"
                    if full_name in sys.modules:
                        module = importlib.reload(sys.modules[full_name])
                    else:
                        module = importlib.import_module(full_name)
                else:
                    spec = importlib.util.spec_from_file_location(f"_custom_dir_{mod_name}", str(file_path))
                    if spec is None or spec.loader is None:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
            except Exception as exc:
                logger.error("Strateji modülü yüklenemedi (%s): %s", mod_name, exc)
                continue

            self._register_module_strategies(
                module=module,
                mod_name=mod_name,
                file_path=file_path,
                is_builtin=(mod_name in _BUILTIN_MODULES),
                discovered=discovered,
            )

        # Kalıcı özel strateji dizini (Docker / Coolify volume desteği)
        if (
            self.custom_strategies_dir is not None
            and self.custom_strategies_dir.exists()
            and self.custom_strategies_dir.resolve() != self.strategies_dir.resolve()
        ):
            for file_path in sorted(self.custom_strategies_dir.glob("*.py")):
                mod_name = file_path.stem
                if mod_name.startswith("_") or mod_name in _SKIP_MODULES:
                    continue
                try:
                    dyn_name = f"_smc_custom_{mod_name}"
                    spec = importlib.util.spec_from_file_location(dyn_name, str(file_path))
                    if spec is None or spec.loader is None:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[dyn_name] = module
                    spec.loader.exec_module(module)
                except Exception as exc:
                    logger.error("Özel strateji modülü yüklenemedi (%s): %s", file_path.name, exc)
                    continue

                self._register_module_strategies(
                    module=module,
                    mod_name=mod_name,
                    file_path=file_path,
                    is_builtin=False,
                    discovered=discovered,
                )

        self._entries = discovered
        return {k: v.instance for k, v in self._entries.items()}

    def list_entries(self) -> list[StrategyEntry]:
        return [self._entries[k] for k in sorted(self._entries.keys())]

    def list_all(self) -> list[BaseStrategy]:
        return [e.instance for e in self.list_entries()]

    def list_metadata(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for e in self.list_entries():
            meta = e.instance.metadata()
            meta["is_builtin"] = e.is_builtin
            meta["file_name"] = e.file_path.name
            out.append(meta)
        return out

    def get(self, strategy_id: str) -> BaseStrategy | None:
        entry = self._entries.get(strategy_id)
        return entry.instance if entry else None

    def get_entry(self, strategy_id: str) -> StrategyEntry | None:
        return self._entries.get(strategy_id)

    def ids(self) -> list[str]:
        return sorted(self._entries.keys())

    def get_source_code(self, strategy_id: str) -> str:
        entry = self._entries.get(strategy_id)
        if entry is None or not entry.file_path.exists():
            raise KeyError(f"Strateji bulunamadı: {strategy_id}")
        return entry.file_path.read_text(encoding="utf-8")

    @staticmethod
    def list_templates() -> list[dict[str, str]]:
        return list(STRATEGY_TEMPLATES)

    def validate_custom_source(
        self,
        code: str,
        overwrite_id: str | None = None,
    ) -> dict[str, Any]:
        """Özel strateji kodunu AST + bellek içi yükleme + 230 mumluk dry-run ile doğrular."""
        if not code or not code.strip():
            raise ValueError("Strateji kodu boş olamaz")
        if len(code) > 150_000:
            raise ValueError("Strateji kodu 150 KB sınırını aşıyor")

        # 1. Syntax doğrulaması
        try:
            ast.parse(code)
        except SyntaxError as exc:
            raise ValueError(f"Python sözdizimi hatası (satır {exc.lineno}): {exc.msg}") from exc

        # 2. Geçici modül alanı içinde yükle (Python 3.13 dataclass/pydantic sys.modules araması için geçici kaydet)
        tmp_mod_name = "_smc_strategy_dryrun"
        tmp_mod = types.ModuleType(tmp_mod_name)
        prev_mod = sys.modules.get(tmp_mod_name)
        sys.modules[tmp_mod_name] = tmp_mod
        try:
            exec(compile(code, "<custom_strategy>", "exec"), tmp_mod.__dict__)
        except Exception as exc:
            raise ValueError(f"Strateji kodu çalıştırılırken hata: {type(exc).__name__}: {exc}") from exc
        finally:
            if prev_mod is None:
                sys.modules.pop(tmp_mod_name, None)
            else:
                sys.modules[tmp_mod_name] = prev_mod

        # 3. BaseStrategy alt sınıfını bul
        found_cls: type[BaseStrategy] | None = None
        for _, obj in inspect.getmembers(tmp_mod, inspect.isclass):
            if (
                issubclass(obj, BaseStrategy)
                and obj is not BaseStrategy
                and obj.__module__ == tmp_mod.__name__
            ):
                found_cls = obj
                break

        if found_cls is None:
            raise ValueError("Kod içinde BaseStrategy sınıfından miras alan bir strateji sınıfı bulunamadı")

        try:
            instance = found_cls()
        except Exception as exc:
            raise ValueError(f"Strateji sınıfı başlatılamadı: {exc}") from exc

        sid = str(getattr(instance, "id", "") or "").strip()
        sname = str(getattr(instance, "name", "") or "").strip()
        if not _VALID_ID_RE.match(sid):
            raise ValueError(
                f"Geçersiz strateji id ('{sid}'). Küçük harf ile başlamalı, 3-49 karakter ve yalnız [a-z0-9_] içermelidir."
            )
        if not sname:
            raise ValueError("Strateji 'name' alanı boş olamaz")

        existing = self._entries.get(sid)
        if existing is not None:
            if existing.is_builtin:
                raise ValueError(f"'{sid}' yerleşik bir strateji kimliğidir; farklı bir id kullanın.")
            if overwrite_id != sid:
                raise ValueError(f"'{sid}' kimliğine sahip başka bir özel strateji zaten var.")

        # 4. Dry-run: 230 sentetik kapanmış mumda evaluate() testi
        sample_bars = _make_synthetic_bars(230)
        try:
            defaults = instance.params_model().model_dump()
            ctx = StrategyContext(
                symbol="XAUUSD",
                timeframe=instance.recommended_timeframe,
                bars=sample_bars,
                live_price=sample_bars[-1].close,
                tp_r_multiple=2.0,
                params=defaults,
            )
            decision = instance.evaluate(ctx)
        except Exception as exc:
            raise ValueError(f"Dry-run değerlendirme hatası: {type(exc).__name__}: {exc}") from exc

        if not isinstance(decision, StrategyDecision):
            raise ValueError("evaluate() metodu bir StrategyDecision nesnesi döndürmelidir")

        return {
            "ok": True,
            "metadata": instance.metadata(),
            "dry_run": {
                "stage_code": decision.stage_code,
                "setup": decision.setup.value,
                "score": decision.score,
                "reason": decision.reason,
            },
        }

    def save_custom_strategy(
        self,
        code: str,
        overwrite_id: str | None = None,
    ) -> dict[str, Any]:
        """Kodu doğrular, strategies/custom_<id>.py olarak kaydeder ve registry'yi yeniler."""
        validation = self.validate_custom_source(code, overwrite_id=overwrite_id)
        sid = str(validation["metadata"]["id"])

        existing = self._entries.get(sid)
        if existing is not None and not existing.is_builtin:
            dest = existing.file_path
        else:
            target_dir = self.custom_strategies_dir or self.strategies_dir
            target_dir.mkdir(parents=True, exist_ok=True)
            slug = sid if sid.startswith("custom_") else f"custom_{sid}"
            dest = target_dir / f"{slug}.py"

        tmp = dest.with_suffix(".py.tmp")
        tmp.write_text(code, encoding="utf-8")
        tmp.replace(dest)

        self.discover()
        entry = self._entries.get(sid)
        if entry is None:
            raise RuntimeError("Strateji dosyası kaydedildi ancak keşfedilemedi")
        return {
            "ok": True,
            "strategy_id": sid,
            "file_name": entry.file_path.name,
            "metadata": entry.instance.metadata(),
            "dry_run": validation["dry_run"],
        }

    def delete_custom_strategy(self, strategy_id: str) -> dict[str, Any]:
        """Yalnızca kullanıcının eklediği özel stratejiyi diskten siler."""
        entry = self._entries.get(strategy_id)
        if entry is None:
            raise KeyError(f"Strateji bulunamadı: {strategy_id}")
        if entry.is_builtin:
            raise ValueError("Yerleşik stratejiler diskten silinemez; bunun yerine pasif hale getirebilirsiniz.")

        file_name = entry.file_path.name
        mod_full = f"app.backend.strategies.{entry.module_name}"
        if entry.file_path.exists():
            entry.file_path.unlink()
        sys.modules.pop(mod_full, None)
        sys.modules.pop(f"_smc_custom_{entry.module_name}", None)
        sys.modules.pop(f"_custom_dir_{entry.module_name}", None)
        self.discover()
        return {"ok": True, "deleted": strategy_id, "file_name": file_name}


_DEFAULT_REGISTRY: StrategyRegistry | None = None


def get_strategy_registry() -> StrategyRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = StrategyRegistry()
    return _DEFAULT_REGISTRY
