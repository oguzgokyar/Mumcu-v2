"""Biquote.io SignalR WebSocket istemcisi.

Blueprint kuralları:
- Negotiate POST -> connectionToken -> SignalR WS handshake + Record Separator (\x1e)
- 15 sn'de bir {"type":6}\x1e ping
- NAS100/US100/NDX <-> USTEC çift yönlü alias haritası
- Bayat tick koruması (get_latest_tick max_age_seconds)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

import httpx
import websockets

from app.backend.common.instruments import (
    REVERSE_ALIAS_MAP,
    SYMBOL_ALIAS_MAP,
    infer_instrument_spec,
    normalize_symbol,
)
from app.backend.common.types import Tick

logger = logging.getLogger(__name__)

RS = "\x1e"
NEGOTIATE_URL = "https://biquote.io/hubs/tick/negotiate?negotiateVersion=1"
WS_URL_TEMPLATE = "wss://biquote.io/hubs/tick?id={token}"

TickCallback = Callable[[Tick], Awaitable[None] | None]


class BiquoteWebSocketClient:
    def __init__(
        self,
        symbols: list[str] | None = None,
        on_tick: TickCallback | None = None,
        negotiate_url: str = NEGOTIATE_URL,
        ws_url_template: str = WS_URL_TEMPLATE,
    ) -> None:
        self._negotiate_url = negotiate_url
        self._ws_url_template = ws_url_template
        self.on_tick = on_tick
        self._symbols: set[str] = set()
        self._ticks: dict[str, Tick] = {}
        self._ws: Any = None
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self.connected = False
        self.last_error: str | None = None
        self.last_message_epoch: float = 0.0

        if symbols:
            for s in symbols:
                self._symbols.add(self._to_wire_symbol(s))

    @staticmethod
    def _to_wire_symbol(symbol: str) -> str:
        norm = normalize_symbol(symbol)
        return SYMBOL_ALIAS_MAP.get(norm, norm)

    def _expand_aliases(self, wire_symbol: str) -> list[str]:
        norm = normalize_symbol(wire_symbol)
        names = [norm]
        for alias in REVERSE_ALIAS_MAP.get(norm, []):
            if alias not in names:
                names.append(alias)
        return names

    def get_latest_tick(self, symbol: str, max_age_seconds: float = 15.0) -> Tick | None:
        sym = normalize_symbol(symbol)
        tick = self._ticks.get(sym)
        if tick is None:
            wire = self._to_wire_symbol(sym)
            tick = self._ticks.get(wire)
        if tick is None:
            return None
        if max_age_seconds > 0 and (time.time() - tick.epoch) > max_age_seconds:
            return None
        return tick

    def all_ticks(self, max_age_seconds: float = 60.0) -> dict[str, Tick]:
        now = time.time()
        return {
            sym: t
            for sym, t in self._ticks.items()
            if max_age_seconds <= 0 or (now - t.epoch) <= max_age_seconds
        }

    async def ensure_subscribed(self, symbols: list[str]) -> None:
        new_wire = [self._to_wire_symbol(s) for s in symbols if s]
        added = [s for s in new_wire if s not in self._symbols]
        self._symbols.update(new_wire)
        if added and self._ws is not None and self.connected:
            try:
                await self._send_subscribe(self._ws, added)
            except Exception as exc:
                logger.debug("WS dinamik abonelik hatası: %s", exc)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="biquote_ws")

    async def stop(self) -> None:
        self._running = False
        self.connected = False
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _negotiate(self) -> str:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(self._negotiate_url)
            resp.raise_for_status()
            data = resp.json()
            token = data.get("connectionToken") or data.get("connectionId")
            if not token:
                raise RuntimeError("Biquote negotiate connectionToken döndürmedi")
            return str(token)

    async def _send_subscribe(self, ws: Any, symbols: list[str]) -> None:
        if not symbols:
            return
        payload = json.dumps({"type": 1, "target": "Subscribe", "arguments": [symbols]}) + RS
        await ws.send(payload)

    async def _ping_loop(self, ws: Any) -> None:
        while self._running and self.connected:
            await asyncio.sleep(15.0)
            try:
                await ws.send(json.dumps({"type": 6}) + RS)
            except Exception:
                break

    async def _run_loop(self) -> None:
        while self._running:
            ping_task: asyncio.Task[None] | None = None
            try:
                token = await self._negotiate()
                ws_url = self._ws_url_template.format(token=token)
                async with websockets.connect(
                    ws_url,
                    ping_interval=20,
                    ping_timeout=15,
                    open_timeout=12,
                ) as ws:
                    self._ws = ws
                    await ws.send(json.dumps({"protocol": "json", "version": 1}) + RS)
                    # Handshake yanıtını bekle
                    _ = await asyncio.wait_for(ws.recv(), timeout=10.0)
                    self.connected = True
                    self.last_error = None
                    if self._symbols:
                        await self._send_subscribe(ws, sorted(self._symbols))

                    ping_task = asyncio.create_task(self._ping_loop(ws), name="biquote_ws_ping")
                    async for raw in ws:
                        self.last_message_epoch = time.time()
                        await self._process_frame(str(raw))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.last_error = str(exc)
                logger.warning("Biquote WS bağlantı hatası: %s", exc)
            finally:
                self.connected = False
                self._ws = None
                if ping_task is not None:
                    ping_task.cancel()
            if self._running:
                await asyncio.sleep(3.0)

    async def _process_frame(self, raw_frame: str) -> None:
        for chunk in raw_frame.split(RS):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                msg = json.loads(chunk)
            except json.JSONDecodeError:
                continue
            if msg.get("target") == "ReceiveTick" and msg.get("arguments"):
                arg = msg["arguments"][0]
                if isinstance(arg, dict):
                    await self._handle_tick(arg)
                elif isinstance(arg, list):
                    for item in arg:
                        if isinstance(item, dict):
                            await self._handle_tick(item)

    async def _handle_tick(self, payload: dict[str, Any]) -> None:
        wire_sym = str(payload.get("symbol") or payload.get("s") or payload.get("ticker") or "").upper()
        if not wire_sym:
            return

        bid = _to_float(payload.get("bid") or payload.get("b") or payload.get("price") or payload.get("p"))
        ask = _to_float(payload.get("ask") or payload.get("a") or bid)
        if bid is None and ask is None:
            return
        bid = bid if bid is not None else ask
        ask = ask if ask is not None else bid
        assert bid is not None and ask is not None

        mid = (bid + ask) / 2.0
        spec = infer_instrument_spec(wire_sym)
        spread_raw = max(0.0, ask - bid)
        spread_pips = round(spread_raw / spec.pip_size, 2) if spec.pip_size > 0 else 0.0

        prev = self._ticks.get(wire_sym)
        direction = 0
        if prev is not None:
            if mid > prev.mid:
                direction = 1
            elif mid < prev.mid:
                direction = -1

        now_epoch = time.time()
        now_dt = datetime.fromtimestamp(now_epoch, tz=timezone.utc)

        for sym_name in self._expand_aliases(wire_sym):
            tick = Tick(
                symbol=sym_name,
                bid=bid,
                ask=ask,
                mid=mid,
                spread_raw=spread_raw,
                spread_pips=spread_pips,
                high=_to_float(payload.get("high") or payload.get("h")),
                low=_to_float(payload.get("low") or payload.get("l")),
                direction=direction,
                source="biquote_ws",
                timestamp=now_dt,
                epoch=now_epoch,
            )
            self._ticks[sym_name] = tick
            if self.on_tick is not None:
                res = self.on_tick(tick)
                if asyncio.iscoroutine(res):
                    await res


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
