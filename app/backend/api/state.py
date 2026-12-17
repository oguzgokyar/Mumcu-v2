"""Uygulama servis konteyneri (DI)."""

from __future__ import annotations

from dataclasses import dataclass

from app.backend.api.websocket_hub import TickStreamCoalescer, WebSocketHub
from app.backend.common.clock import Clock, SystemClock
from app.backend.common.types import Tick
from app.backend.engine.autopilot import PaperAutopilotEngine
from app.backend.engine.backtest import BacktestEngine
from app.backend.engine.data_hydrator import SymbolDataHydrator
from app.backend.engine.device_gateway import DeviceGatewayBridge
from app.backend.engine.notes_store import StrategyNotesStore
from app.backend.engine.scanner import MultiAssetScanner
from app.backend.engine.settings_service import StrategySettingsService
from app.backend.engine.shields import NewsGuard
from app.backend.engine.system_update import SystemUpdateService
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.registry import StrategyRegistry


@dataclass
class AppContext:
    clock: Clock
    db: DatabaseManager
    ws_hub: WebSocketHub
    coalescer: TickStreamCoalescer
    router: MarketDataRouter
    registry: StrategyRegistry
    scanner: MultiAssetScanner
    news_guard: NewsGuard
    settings: StrategySettingsService
    autopilot: PaperAutopilotEngine
    bridge: DeviceGatewayBridge
    backtest: BacktestEngine
    hydrator: SymbolDataHydrator
    updater: SystemUpdateService
    notes: StrategyNotesStore


def build_app_context(
    db: DatabaseManager | None = None,
    clock: Clock | None = None,
) -> AppContext:
    clk = clock or SystemClock()
    database = db or DatabaseManager(clock=clk)
    ws_hub = WebSocketHub()
    coalescer = TickStreamCoalescer(ws_hub, interval_sec=0.25)
    registry = StrategyRegistry()
    news_guard = NewsGuard()

    # Geç bağlanacak fast-tick handler için referans
    ap_holder: dict[str, PaperAutopilotEngine] = {}

    def on_fast_tick(tick: Tick) -> None:
        ap = ap_holder.get("ap")
        if ap is not None:
            ap.manage_symbol_on_tick(tick.symbol, tick.mid)
        coalescer.push(tick)

    router = MarketDataRouter(on_tick=on_fast_tick)
    scanner = MultiAssetScanner(router=router, registry=registry, clock=clk)
    settings = StrategySettingsService(db=database, registry=registry, news_guard=news_guard)

    async def on_ap_event(event: str, payload: dict) -> None:
        await ws_hub.broadcast(event, payload)

    bridge = DeviceGatewayBridge(db=database, on_event=on_ap_event)
    autopilot = PaperAutopilotEngine(
        db=database,
        router=router,
        registry=registry,
        scanner=scanner,
        clock=clk,
        news_guard=news_guard,
        settings=settings,
        on_event=on_ap_event,
        bridge=bridge,
    )
    ap_holder["ap"] = autopilot
    backtest = BacktestEngine(
        router=router,
        registry=registry,
        db=database,
        news_guard=news_guard,
        settings=settings,
    )
    hydrator = SymbolDataHydrator(
        router=router,
        news_guard=news_guard,
        db=database,
        clock=clk,
        on_event=on_ap_event,
        auto_schedule_enabled=False,
    )
    updater = SystemUpdateService(
        clock=clk,
        db=database,
        registry=registry,
    )
    notes = StrategyNotesStore(clock=clk)

    return AppContext(
        clock=clk,
        db=database,
        ws_hub=ws_hub,
        coalescer=coalescer,
        router=router,
        registry=registry,
        scanner=scanner,
        news_guard=news_guard,
        settings=settings,
        autopilot=autopilot,
        bridge=bridge,
        backtest=backtest,
        hydrator=hydrator,
        updater=updater,
        notes=notes,
    )
