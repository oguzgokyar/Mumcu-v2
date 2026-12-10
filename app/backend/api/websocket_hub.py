"""WebSocket Hub ve 250 ms TickStreamCoalescer (Blueprint §4.1)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import WebSocket

from app.backend.common.types import Tick


class WebSocketHub:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def broadcast(self, event: str, data: Any) -> None:
        if not self._clients:
            return
        message = json.dumps({"event": event, "data": data}, ensure_ascii=False, default=str)
        async with self._lock:
            targets = list(self._clients)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._clients.discard(ws)


class TickStreamCoalescer:
    """250 ms pencereyle tick'leri birleştirir; ara yüksek/düşük iğneleri (window_high/low) korur."""

    def __init__(self, hub: WebSocketHub, interval_sec: float = 0.25) -> None:
        self.hub = hub
        self.interval_sec = interval_sec
        self._pending: dict[str, dict[str, Any]] = {}
        self._last_sent_mid: dict[str, float] = {}

    def push(self, tick: Tick) -> None:
        existing = self._pending.get(tick.symbol)
        if existing is None:
            prev = self._last_sent_mid.get(tick.symbol)
            if prev is not None and prev == tick.mid:
                return
            win_high = tick.mid
            win_low = tick.mid
        else:
            win_high = max(float(existing.get("window_high", tick.mid)), tick.mid)
            win_low = min(float(existing.get("window_low", tick.mid)), tick.mid)

        self._pending[tick.symbol] = {
            "symbol": tick.symbol,
            "bid": tick.bid,
            "ask": tick.ask,
            "mid": tick.mid,
            "window_high": win_high,
            "window_low": win_low,
            "spread_pips": tick.spread_pips,
            "direction": tick.direction,
            "source": tick.source,
            "timestamp": tick.timestamp.isoformat(),
            "epoch": tick.epoch,
        }

    async def flush_once(self) -> int:
        if not self._pending:
            return 0
        batch = self._pending
        self._pending = {}
        for sym, item in batch.items():
            self._last_sent_mid[sym] = item["mid"]
        await self.hub.broadcast("market_tick", {"ticks": batch})
        return len(batch)

    async def flush_loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval_sec)
            try:
                await self.flush_once()
            except Exception:
                pass
