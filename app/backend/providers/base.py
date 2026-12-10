"""Pluggable veri sağlayıcı sözleşmesi."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.backend.common.types import OHLCVBar, Tick


class MarketDataProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def fetch_bars(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 300,
        closed_only: bool = False,
    ) -> list[OHLCVBar]:
        ...

    @abstractmethod
    async def fetch_quote(self, symbol: str) -> Tick | None:
        ...
