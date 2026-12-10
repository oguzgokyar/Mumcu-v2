"""Yeni Strateji Şablonu.

Kendi stratejinizi eklemek için:
1. Bu dosyayı aynı klasörde alt çizgi OLMADAN yeni bir adla kopyalayın (örn. my_ote_strategy.py).
2. `id`, `name`, `description` ve `params_model` alanlarını düzenleyin.
3. `evaluate(self, ctx)` içinde yalnızca `ctx.bars` (kapanmış mumlar) kullanarak karar üretin.
4. Sunucuyu yeniden başlattığınızda (veya Stratejiler ekranından Yenile'ye bastığınızda)
   strateji otomatik olarak hem Canlı Takip'e, hem Çoklu Tarayıcıya, hem Otopilot'a hem de Backtest'e eklenir.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.backend.common.types import Direction, StrategyDecision
from app.backend.strategies.base import BaseStrategy, StrategyContext


class MyCustomParams(BaseModel):
    swing_length: int = Field(default=5, ge=2, le=30, title="Swing Uzunluğu")


class MyCustomStrategy(BaseStrategy):
    id = "my_custom_strategy"
    name = "Özel SMC Stratejim"
    description = "Kendi özel SMC kurallarınızı bu sınıfa yazın."
    category = "Özel"
    recommended_timeframe = "1h"
    recommended_timeframes = ["1h", "4h"]
    required_indicators = ["swing_highs_lows"]
    params_model = MyCustomParams

    def evaluate(self, ctx: StrategyContext) -> StrategyDecision:
        _ = self.parse_params(ctx.params)
        return StrategyDecision(
            strategy_id=self.id,
            strategy_name=self.name,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            setup=Direction.NONE,
            score=0,
            stage_code="NO_ZONE",
            reason="Şablon strateji",
        )
