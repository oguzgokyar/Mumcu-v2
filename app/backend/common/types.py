"""Ortak veri modelleri ve tipler."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class TimeFrame(str, Enum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"

    @property
    def seconds(self) -> int:
        return {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "30m": 1800,
            "1h": 3600,
            "4h": 14400,
            "1d": 86400,
        }[self.value]


class Direction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    NONE = "NONE"


class AssetClass(str, Enum):
    FOREX = "forex"
    COMMODITY = "commodity"
    INDEX = "index"
    STOCK = "stock"
    CSV = "csv"


class OHLCVBar(BaseModel):
    symbol: str
    timeframe: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    is_open: bool = False

    @model_validator(mode="after")
    def _validate_bar(self) -> "OHLCVBar":
        if self.timestamp.tzinfo is None:
            self.timestamp = self.timestamp.replace(tzinfo=timezone.utc)
        else:
            self.timestamp = self.timestamp.astimezone(timezone.utc)
        if self.high < self.low:
            raise ValueError(f"high ({self.high}) < low ({self.low})")
        return self

    def to_chart_dict(self) -> dict[str, Any]:
        return {
            "time": int(self.timestamp.timestamp()),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "is_open": self.is_open,
        }


class Tick(BaseModel):
    symbol: str
    bid: float
    ask: float
    mid: float
    spread_raw: float = 0.0
    spread_pips: float = 0.0
    high: float | None = None
    low: float | None = None
    direction: int = 0
    source: str = "biquote_ws"
    timestamp: datetime
    epoch: float


class OverlayZone(BaseModel):
    kind: Literal["fvg", "ob", "liquidity", "session"]
    direction: Literal["bullish", "bearish", "neutral"]
    start_time: int
    end_time: int
    top: float
    bottom: float
    mitigated: bool = False
    label: str = ""


class OverlayLine(BaseModel):
    kind: Literal["bos", "choch", "liquidity", "sl", "tp", "entry", "prev_hl"]
    direction: Literal["bullish", "bearish", "neutral"]
    start_time: int
    end_time: int
    price: float
    label: str = ""


class OverlayMarker(BaseModel):
    time: int
    position: Literal["aboveBar", "belowBar", "inBar"]
    shape: Literal["arrowUp", "arrowDown", "circle", "square"]
    color: str
    text: str


class StrategyDecision(BaseModel):
    strategy_id: str
    strategy_name: str
    symbol: str
    timeframe: str
    setup: Direction = Direction.NONE
    score: int = 0
    stage_code: str = "NO_ZONE"
    reason: str = ""
    entry_price: float | None = None
    stop_loss: float | None = None
    take_profit_1: float | None = None
    take_profit_2: float | None = None
    atr14: float | None = None
    bar_time: datetime | None = None
    zone_key: str | None = None
    zone_top: float | None = None
    zone_bottom: float | None = None
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    checklist: list[dict[str, Any]] = Field(default_factory=list)
    overlays: dict[str, Any] = Field(default_factory=dict)


class DecisionTrace(BaseModel):
    symbol: str
    strategy_id: str
    strategy_name: str = ""
    timeframe: str = "1h"
    bar_time: datetime | None = None
    score: int = 0
    setup: Direction = Direction.NONE
    stage: Literal["data", "setup", "shields", "signal", "risk", "order"] = "data"
    code: str = "NO_DATA"
    reason: str = ""
    price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SignalRecord(BaseModel):
    id: int | None = None
    signal_uid: str
    symbol: str
    strategy_id: str
    strategy_name: str = ""
    timeframe: str = "1h"
    direction: Direction
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    score: int
    reason: str = ""
    status: Literal["ACTIVE", "EXECUTED", "EXPIRED", "CANCELLED"] = "ACTIVE"
    created_at: datetime
    closed_at: datetime | None = None
    expires_at: datetime | None = None
    invalidation_reason: str | None = None
    zone_key: str | None = None
    checklist: list[dict[str, Any]] = Field(default_factory=list)


class TradeRecord(BaseModel):
    id: int | None = None
    signal_uid: str
    symbol: str
    strategy_id: str
    strategy_name: str = ""
    timeframe: str = "1h"
    direction: Direction
    entry_price: float
    stop_loss: float
    take_profit: float
    lot_size: float
    status: Literal["OPEN", "CLOSED"] = "OPEN"
    entry_time: datetime
    exit_price: float | None = None
    exit_time: datetime | None = None
    pnl: float | None = None
    exit_reason: str | None = None
    # Canlı zenginleştirilmiş alanlar
    current_price: float | None = None
    unrealized_pnl: float | None = None
    sl_risk_usd: float | None = None
    tp_val_usd: float | None = None
    r_multiple: float | None = None


class ShieldConfig(BaseModel):
    calendar_guard_enabled: bool = True
    block_holidays: bool = True
    block_weekly_open: bool = True
    news_guard_enabled: bool = True
    news_before_min: int = 45
    news_after_min: int = 15
    reentry_cooldown_min: float = 15.0
    max_feed_drift_atr: float = 0.35
    max_signal_drift_r: float = 0.25
    cap_at_next_h1_close: bool = True
    zone_reuse_ttl_hours: int = 168


class AutopilotConfig(BaseModel):
    enabled: bool = False
    initial_balance: float = 50000.0
    risk_pct: float = Field(default=1.0, ge=0.1, le=5.0)
    max_open_positions: int = Field(default=5, ge=1, le=20)
    daily_drawdown_limit_pct: float = Field(default=3.0, gt=0.0, le=50.0)
    min_signal_score: int = Field(default=70, ge=0, le=100)
    tp_r_multiple: float = Field(default=2.0, ge=0.5, le=10.0)
    include_open_stop_risk: bool = True
    scan_timeframe_mode: Literal["strategy_recommended", "fixed"] = "strategy_recommended"
    scan_timeframe: str = "15m"
    scan_interval_sec: int = Field(default=20, ge=10, le=600)
    enabled_strategies: list[str] = Field(default_factory=list)


class GlobalSettings(BaseModel):
    scan_timeframe_mode: Literal["strategy_recommended", "fixed"] = "strategy_recommended"
    scan_timeframe: str = "15m"
    scan_interval_sec: int = Field(default=20, ge=10, le=600)
    initial_balance: float = Field(default=50000.0, gt=0)
    risk_pct: float = Field(default=1.0, ge=0.1, le=5.0)
    tp_r_multiple: float = Field(default=2.0, ge=0.5, le=10.0)
    commission_bps: float = Field(default=0.35, ge=0.0, le=50.0)
    max_open_positions: int = Field(default=5, ge=1, le=20)
    daily_drawdown_limit_pct: float = Field(default=3.0, gt=0.0, le=50.0)
    min_signal_score: int = Field(default=70, ge=0, le=100)
    include_open_stop_risk: bool = True
    use_dynamic_spread: bool = True
    killzone_only: bool = False
    shields: ShieldConfig = Field(default_factory=ShieldConfig)


class StrategyRiskConfig(BaseModel):
    """Stratejiye özel SL / TP politikası (varsayılan: yapısal SL + global/özel R:R TP)."""

    sl_mode: Literal["strategy", "atr", "pips", "pct"] = "strategy"
    sl_value: float | None = Field(default=None, gt=0)
    tp_mode: Literal["rr", "atr", "pips", "pct"] = "rr"
    tp_value: float | None = Field(default=None, gt=0)

    def describe(self, fallback_tp_r: float = 2.0) -> str:
        if self.sl_mode == "strategy":
            sl_txt = "Yapısal"
        elif self.sl_mode == "atr":
            sl_txt = f"{self.sl_value or 1.5:g} ATR"
        elif self.sl_mode == "pips":
            sl_txt = f"{self.sl_value or 20:g}p"
        else:
            sl_txt = f"%{self.sl_value or 0.5:g}"

        if self.tp_mode == "rr":
            tp_txt = f"{self.tp_value or fallback_tp_r:g}R"
        elif self.tp_mode == "atr":
            tp_txt = f"{self.tp_value or 3.0:g} ATR"
        elif self.tp_mode == "pips":
            tp_txt = f"{self.tp_value or 40:g}p"
        else:
            tp_txt = f"%{self.tp_value or 1.0:g}"
        return f"{sl_txt} / {tp_txt}"


class StrategySettingUpdate(BaseModel):
    enabled: bool | None = None
    autopilot_enabled: bool | None = None
    default_timeframe: str | None = None
    params: dict[str, Any] | None = None
    risk_config: StrategyRiskConfig | None = None


class BacktestRequest(BaseModel):
    symbol: str = "XAUUSD"
    symbols: list[str] | None = None
    timeframe: str = "1h"
    timeframe_mode: Literal["strategy_default", "fixed"] = "fixed"
    strategy_ids: list[str]
    strategy_params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    strategy_risk: dict[str, StrategyRiskConfig] = Field(default_factory=dict)
    source: Literal["archive", "auto", "biquote", "yahoo", "csv"] = "archive"
    csv_name: str | None = None
    years: float = Field(default=4.0, ge=0.05, le=10.0)
    start_date: str | None = None
    end_date: str | None = None
    limit: int = Field(default=1000, ge=100, le=150000)
    initial_balance: float = Field(default=50000.0, gt=0)
    risk_pct: float = Field(default=1.0, ge=0.1, le=5.0)
    commission_bps: float = Field(default=0.35, ge=0.0, le=50.0)
    slippage_pips: float = Field(default=0.5, ge=0.0, le=20.0)
    tp_r_multiple: float = Field(default=2.0, ge=0.5, le=10.0)
    use_calendar_shield: bool = True
    use_news_shield: bool = True
    use_dynamic_spread: bool = True
    killzone_only: bool = False
    candle_align: Literal["ny_close", "utc"] = "ny_close"
    reentry_cooldown_bars: int = Field(default=2, ge=0, le=50)
