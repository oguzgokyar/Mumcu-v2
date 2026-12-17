"""Modüler çoklu strateji sözleşmesi (BaseStrategy).

Yeni strateji eklemek için bu sınıftan miras alan bir .py dosyasını
app/backend/strategies/ klasörüne bırakmanız yeterlidir.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.backend.common.types import OHLCVBar, StrategyDecision


def empty_overlays(strategy_id: str | None = None) -> dict[str, Any]:
    """Standart strateji-odaklı grafik overlay iskeleti."""
    return {
        "strategy_id": strategy_id,
        "layers_meta": [],
        "fvgs": [],
        "obs": [],
        "bos_choch": [],
        "swings": [],
        "liquidity": [],
        "indicator_lines": [],
        "markers": [],
        "suppress_setup_zone_box": False,
    }


def make_layer_meta(
    key: str,
    label: str,
    *,
    default_visible: bool = True,
    color: str = "blue",
    count: int = 0,
) -> dict[str, Any]:
    """Kokpit katman çubuğu için tek bir katman tanımı."""
    return {
        "key": key,
        "label": label,
        "default_visible": default_visible,
        "color": color,
        "count": count,
    }


def tag_overlay_item(
    item: dict[str, Any],
    *,
    role: str = "context",
    label: str | None = None,
    color: str | None = None,
    fill_color: str | None = None,
    border_color: str | None = None,
    line_style: str | None = None,
    line_width: float | None = None,
) -> dict[str, Any]:
    """Overlay öğesinin kopyasına strateji görsel yönerge alanlarını ekler."""
    out = dict(item)
    out["role"] = role
    if label is not None:
        out["label"] = label
    if color is not None:
        out["color"] = color
    if fill_color is not None:
        out["fill_color"] = fill_color
    if border_color is not None:
        out["border_color"] = border_color
    if line_style is not None:
        out["line_style"] = line_style
    if line_width is not None:
        out["line_width"] = line_width
    return out


class EmptyParams(BaseModel):
    pass


@dataclass
class StrategyContext:
    symbol: str
    timeframe: str
    bars: list[OHLCVBar]  # Yalnızca kapanmış mumlar!
    live_price: float
    tp_r_multiple: float = 2.0
    params: dict[str, Any] = field(default_factory=dict)
    smc_cache: dict[tuple[int, bool], dict[str, Any]] = field(default_factory=dict)
    htf_bars: dict[str, list[OHLCVBar]] = field(default_factory=dict)  # İsteğe bağlı kapanmış üst TF mumları


class BaseStrategy(ABC):
    id: str = ""
    name: str = ""
    description: str = ""
    category: str = "SMC"
    recommended_timeframe: str = "15m"
    recommended_timeframes: list[str] = ["15m", "1h"]
    required_indicators: list[str] = []
    params_model: type[BaseModel] = EmptyParams

    def parse_params(self, raw: dict[str, Any] | None = None) -> BaseModel:
        return self.params_model.model_validate(raw or {})

    def metadata(self) -> dict[str, Any]:
        defaults = self.params_model().model_dump()
        schema = self.params_model.model_json_schema()
        fields_meta: list[dict[str, Any]] = []
        props = schema.get("properties") or {}
        for key, prop in props.items():
            fields_meta.append(
                {
                    "name": key,
                    "title": prop.get("title", key),
                    "description": prop.get("description", ""),
                    "type": prop.get("type", "string"),
                    "enum": prop.get("enum"),
                    "minimum": prop.get("minimum"),
                    "maximum": prop.get("maximum"),
                    "default": defaults.get(key),
                }
            )
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "recommended_timeframe": self.recommended_timeframe,
            "recommended_timeframes": list(self.recommended_timeframes),
            "required_indicators": list(self.required_indicators),
            "defaults": defaults,
            "fields": fields_meta,
        }

    def required_htf_timeframes(
        self,
        params: dict[str, Any] | None = None,
        ltf_timeframe: str | None = None,
    ) -> list[str]:
        """Üst zaman dilimi (MTF) verisi isteyen stratejiler için gereken kapanmış TF listesi."""
        return []

    def make_backtest_signal_fn(
        self,
        bars: list[OHLCVBar],
        req: Any,
        params: dict[str, Any],
        cache: Any,
        *,
        timeframe: str,
        htf_datasets: dict[str, list[OHLCVBar]] | None = None,
    ) -> tuple[Any, Any] | None:
        """
        Modüler O(N) sıfır look-ahead backtest sinyal kancası.
        Alt sınıf tanımlarsa backtest motoru doğrudan bunu kullanır; tanımlamazsa
        yerleşik tablo veya kayan pencereli genel yol devreye girer.
        """
        return None

    @abstractmethod
    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        """
        Kapanmış mumlar ve güncel fiyat üzerinden stratejiyi değerlendirir.
        Sıfır look-ahead zorunludur: yalnızca ctx.bars içindeki kapanmış mumlar kullanılır.
        """
        ...

    def build_overlays(self, ctx: StrategyContext, decision: StrategyDecision) -> dict[str, Any]:
        """
        Canlı takip grafiği için yalnızca bu stratejinin kurulumunda geçerli göstergeleri
        ve görsel yönerge katmanlarını (layers_meta + primary/context öğeleri) döndürür.

        Alt sınıflar kendi kaynak algoritmalarına ve parametrelerine göre bu metodu
        override edebilir. Override etmeyen özel stratejiler için yalnızca
        `decision.overlays` veya `required_indicators` listesindeki geçerli katmanlar üretilir.
        """
        out = empty_overlays(self.id)
        req_set = {str(x).lower() for x in (self.required_indicators or [])}

        # 1. Strateji evaluate() içinde kendi overlay'ini zaten ürettiyse onu kullan
        dec_ov = decision.overlays if isinstance(decision.overlays, dict) else {}
        if dec_ov and any(
            dec_ov.get(k)
            for k in ("fvgs", "obs", "bos_choch", "swings", "liquidity", "indicator_lines", "markers")
        ):
            for k in ("fvgs", "obs", "bos_choch", "swings", "liquidity", "indicator_lines", "markers"):
                if isinstance(dec_ov.get(k), list):
                    out[k] = list(dec_ov[k])
            if isinstance(dec_ov.get("layers_meta"), list) and dec_ov["layers_meta"]:
                out["layers_meta"] = list(dec_ov["layers_meta"])
                out["suppress_setup_zone_box"] = bool(dec_ov.get("suppress_setup_zone_box", False))
                return out
        else:
            # 2. required_indicators içinde SMC göstergeleri varsa yalnızca onları hesapla
            wants_fvg = any("fvg" in r for r in req_set)
            wants_ob = any(r in ("ob", "order_block", "orderblock") or "order_block" in r for r in req_set)
            wants_bos = any("bos" in r or "choch" in r for r in req_set)
            wants_liq = any("liq" in r or "sweep" in r for r in req_set)
            wants_sw = any("swing" in r for r in req_set)

            if any((wants_fvg, wants_ob, wants_bos, wants_liq, wants_sw)) and len(ctx.bars) >= 20:
                from app.backend.engine.smc_causal import compute_smc_overlays

                sw_len = int(ctx.params.get("swing_length", 5) or 5)
                cache_key = (sw_len, False)
                bundle = ctx.smc_cache.get(cache_key)
                if bundle is None:
                    bundle = compute_smc_overlays(ctx.bars, swing_length=sw_len)
                    ctx.smc_cache[cache_key] = bundle
                raw_ov = bundle.get("overlays") or {}
                if wants_fvg:
                    out["fvgs"] = [tag_overlay_item(x, role="context") for x in (raw_ov.get("fvgs") or [])[-5:]]
                if wants_ob:
                    out["obs"] = [tag_overlay_item(x, role="context") for x in (raw_ov.get("obs") or [])[-4:]]
                if wants_bos:
                    out["bos_choch"] = [tag_overlay_item(x, role="context") for x in (raw_ov.get("bos_choch") or [])[-5:]]
                if wants_liq:
                    out["liquidity"] = [tag_overlay_item(x, role="context") for x in (raw_ov.get("liquidity") or [])[-4:]]
                if wants_sw:
                    out["swings"] = list(raw_ov.get("swings") or [])[-20:]

        # Otomatik layers_meta oluştur (yalnızca ilgili/dolu katmanlar)
        meta: list[dict[str, Any]] = []
        if out["fvgs"] or any("fvg" in r for r in req_set):
            meta.append(make_layer_meta("fvg", "FVG", default_visible=True, color="purple", count=len(out["fvgs"])))
        if out["obs"] or any(r in ("ob", "order_block") for r in req_set):
            meta.append(make_layer_meta("ob", "OB", default_visible=True, color="cyan", count=len(out["obs"])))
        if out["bos_choch"] or any("bos" in r or "choch" in r for r in req_set):
            meta.append(make_layer_meta("bos", "BOS/CHoCH", default_visible=True, color="emerald", count=len(out["bos_choch"])))
        if out["liquidity"] or any("liq" in r or "sweep" in r for r in req_set):
            meta.append(make_layer_meta("liquidity", "Likidite", default_visible=True, color="amber", count=len(out["liquidity"])))
        if out["indicator_lines"]:
            meta.append(make_layer_meta("indicators", "Göstergeler", default_visible=True, color="sky", count=len(out["indicator_lines"])))
        if out["markers"]:
            meta.append(make_layer_meta("markers", "İşaretler", default_visible=True, color="emerald", count=len(out["markers"])))
        if out["swings"] or any("swing" in r for r in req_set):
            meta.append(make_layer_meta("swings", "Swings", default_visible=False, color="rose", count=len(out["swings"])))
        out["layers_meta"] = meta
        return out
