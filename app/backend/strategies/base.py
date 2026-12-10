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

    @abstractmethod
    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        """
        Kapanmış mumlar ve güncel fiyat üzerinden stratejiyi değerlendirir.
        Sıfır look-ahead zorunludur: yalnızca ctx.bars içindeki kapanmış mumlar kullanılır.
        """
        ...
