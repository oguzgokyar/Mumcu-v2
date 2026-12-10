"""Enstrüman kataloğu, dinamik çözümleme ve doğru PnL / Risk Lot hesaplayıcısı."""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from app.backend.common.types import AssetClass, Direction

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "instruments.yaml"

SYMBOL_ALIAS_MAP: dict[str, str] = {
    "NAS100": "USTEC",
    "US100": "USTEC",
    "NDX": "USTEC",
    "GER40": "DE40",
    "DAX": "DE40",
    "FTSE": "UK100",
    "USOIL": "WTI",
}

REVERSE_ALIAS_MAP: dict[str, list[str]] = {
    "USTEC": ["NAS100", "US100", "NDX"],
    "DE40": ["GER40", "DAX"],
    "UK100": ["FTSE"],
    "WTI": ["USOIL"],
}

CURRENCY_TO_COUNTRIES: dict[str, list[str]] = {
    "USD": ["US"],
    "XAU": ["US"],
    "XAG": ["US"],
    "WTI": ["US"],
    "BRENT": ["US", "GB"],
    "EUR": ["EU", "DE"],
    "GBP": ["GB"],
    "JPY": ["JP"],
    "CHF": ["CH"],
    "AUD": ["AU"],
    "CAD": ["CA"],
    "NZD": ["NZ"],
    "TRY": ["TR"],
    "CNY": ["CN"],
    "ZAR": ["ZA"],
    "MXN": ["MX"],
    "SEK": ["SE"],
    "NOK": ["NO"],
    "SGD": ["SG"],
}


class InstrumentSpec(BaseModel):
    symbol: str
    name: str
    asset_class: AssetClass = AssetClass.FOREX
    provider: str = "biquote"
    alias: str | None = None
    pip_size: float = 0.0001
    contract_size: float = 100000.0
    digits: int = 5
    default_lot: float = 1.0
    min_lot: float = 0.01
    fixed_sl_distance: float = 0.0020
    signal_ttl_min: int = 60
    quote_is_jpy: bool = False
    currencies: list[str] = Field(default_factory=list)


def normalize_symbol(symbol: str) -> str:
    return symbol.strip().upper()


@lru_cache(maxsize=4)
def _load_catalog_raw(path_str: str) -> dict[str, Any]:
    path = Path(path_str)
    if not path.exists():
        return {"default_watchlist": ["XAUUSD", "EURUSD"], "instruments": {}}
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def get_config_path() -> Path:
    env_path = os.getenv("SMC_INSTRUMENTS_CONFIG")
    return Path(env_path) if env_path else DEFAULT_CONFIG_PATH


def get_default_watchlist() -> list[str]:
    raw = _load_catalog_raw(str(get_config_path()))
    items = raw.get("default_watchlist") or ["XAUUSD", "EURUSD"]
    return [normalize_symbol(s) for s in items]


def list_catalog_instruments() -> list[InstrumentSpec]:
    raw = _load_catalog_raw(str(get_config_path()))
    specs: list[InstrumentSpec] = []
    for sym, cfg in (raw.get("instruments") or {}).items():
        specs.append(InstrumentSpec(symbol=normalize_symbol(sym), **cfg))
    return specs


def infer_instrument_spec(symbol: str) -> InstrumentSpec:
    """Katalogda yoksa sembol adına göre güvenli varsayılan özellikler üretir."""
    sym = normalize_symbol(symbol)
    raw = _load_catalog_raw(str(get_config_path()))
    instruments = raw.get("instruments") or {}
    if sym in instruments:
        return InstrumentSpec(symbol=sym, **instruments[sym])

    # Bilinen kalıplara göre akıllı çıkarım (hisse, FX, emtia, endeks)
    if "XAU" in sym:
        return InstrumentSpec(
            symbol=sym,
            name=sym,
            asset_class=AssetClass.COMMODITY,
            provider="biquote",
            pip_size=0.1,
            contract_size=100.0,
            digits=2,
            default_lot=0.5,
            min_lot=0.01,
            fixed_sl_distance=6.0,
            signal_ttl_min=15,
            currencies=["XAU", "USD"],
        )
    if "XAG" in sym:
        return InstrumentSpec(
            symbol=sym,
            name=sym,
            asset_class=AssetClass.COMMODITY,
            provider="biquote",
            pip_size=0.01,
            contract_size=5000.0,
            digits=3,
            default_lot=0.1,
            min_lot=0.01,
            fixed_sl_distance=0.35,
            signal_ttl_min=30,
            currencies=["XAG", "USD"],
        )
    if any(tok in sym for tok in ("WTI", "USOIL", "BRENT", "UKOIL")):
        return InstrumentSpec(
            symbol=sym,
            name=sym,
            asset_class=AssetClass.COMMODITY,
            provider="biquote",
            alias=SYMBOL_ALIAS_MAP.get(sym),
            pip_size=0.01,
            contract_size=1000.0,
            digits=2,
            default_lot=0.1,
            min_lot=0.01,
            fixed_sl_distance=0.8,
            signal_ttl_min=30,
            currencies=["USD"],
        )
    if any(tok in sym for tok in ("NAS", "TEC", "US30", "SPX", "US500", "DAX", "DE40", "GER40", "UK100", "FTSE", "NDX")):
        idx_ccy = ["EUR"] if any(tok in sym for tok in ("DAX", "DE40", "GER40")) else (
            ["GBP"] if any(tok in sym for tok in ("UK100", "FTSE")) else ["USD"]
        )
        return InstrumentSpec(
            symbol=sym,
            name=sym,
            asset_class=AssetClass.INDEX,
            provider="biquote",
            alias=SYMBOL_ALIAS_MAP.get(sym),
            pip_size=1.0,
            contract_size=1.0,
            digits=1,
            default_lot=1.0,
            min_lot=0.1,
            fixed_sl_distance=50.0,
            signal_ttl_min=15,
            currencies=idx_ccy,
        )
    if len(sym) == 6 and sym.isalpha() and sym.endswith("JPY"):
        return InstrumentSpec(
            symbol=sym,
            name=sym,
            asset_class=AssetClass.FOREX,
            provider="biquote",
            pip_size=0.01,
            contract_size=100000.0,
            digits=3,
            default_lot=1.0,
            min_lot=0.01,
            fixed_sl_distance=0.35,
            signal_ttl_min=90,
            quote_is_jpy=True,
            currencies=[sym[:3], "JPY"],
        )
    if len(sym) == 6 and sym.isalpha() and any(
        sym.endswith(ccy)
        for ccy in ("USD", "EUR", "GBP", "CHF", "AUD", "NZD", "CAD", "TRY", "ZAR", "MXN", "SEK", "NOK", "SGD")
    ):
        return InstrumentSpec(
            symbol=sym,
            name=sym,
            asset_class=AssetClass.FOREX,
            provider="biquote",
            pip_size=0.0001,
            contract_size=100000.0,
            digits=5,
            default_lot=1.0,
            min_lot=0.01,
            fixed_sl_distance=0.0020,
            signal_ttl_min=60,
            currencies=[sym[:3], sym[3:]],
        )

    # Varsayılan: Hisse senedi (örn. AAPL, NVDA, THYAO.IS, GARAN.IS)
    is_bist = sym.endswith(".IS")
    return InstrumentSpec(
        symbol=sym,
        name=sym,
        asset_class=AssetClass.STOCK,
        provider="yahoo",
        pip_size=0.05 if is_bist else 0.01,
        contract_size=1.0,
        digits=2,
        default_lot=100.0 if is_bist else 10.0,
        min_lot=1.0,
        fixed_sl_distance=3.0,
        signal_ttl_min=60,
        currencies=["TRY"] if is_bist else ["USD"],
    )


def calculate_trade_metrics(
    symbol: str,
    direction: Direction | str,
    entry: float,
    curr: float,
    sl: float,
    tp: float,
    lot: float,
) -> tuple[float, float, float, float, float, float]:
    """
    Varlık sınıfına göre doğru PnL, TP değeri, SL riski ve pip mesafeleri.
    Returns: (pnl_usd, tp_val_usd, sl_risk_usd, dist_tp_pips, dist_sl_pips, pip_size)
    """
    spec = infer_instrument_spec(symbol)
    dir_str = direction.value if isinstance(direction, Direction) else str(direction).upper()
    sign = 1.0 if dir_str == "BUY" else -1.0

    price_diff = (curr - entry) * sign
    tp_diff = (tp - entry) * sign
    sl_diff = abs(entry - sl)

    divisor = curr if (spec.quote_is_jpy and curr > 0) else 1.0
    pnl_usd = (price_diff * lot * spec.contract_size) / divisor
    tp_val_usd = (tp_diff * lot * spec.contract_size) / divisor
    sl_risk_usd = (sl_diff * lot * spec.contract_size) / divisor

    pip_size = spec.pip_size if spec.pip_size > 0 else 0.0001
    dist_tp_pips = tp_diff / pip_size
    dist_sl_pips = sl_diff / pip_size

    return (
        round(pnl_usd, 2),
        round(tp_val_usd, 2),
        round(sl_risk_usd, 2),
        round(dist_tp_pips, 2),
        round(dist_sl_pips, 2),
        pip_size,
    )


def risk_based_lot(
    symbol: str,
    direction: Direction | str,
    entry: float,
    sl: float,
    equity: float,
    risk_pct: float,
) -> float:
    """Kasa ve risk yüzdesine göre pozisyon büyüklüğü hesaplar."""
    spec = infer_instrument_spec(symbol)
    if equity <= 0 or risk_pct <= 0 or entry <= 0:
        return spec.min_lot

    _, _, risk_1_lot, _, _, _ = calculate_trade_metrics(
        symbol=symbol,
        direction=direction,
        entry=entry,
        curr=entry,
        sl=sl,
        tp=entry,
        lot=1.0,
    )
    if risk_1_lot <= 0:
        return spec.default_lot

    budget = equity * (risk_pct / 100.0)
    raw_lot = budget / risk_1_lot

    if spec.asset_class == AssetClass.STOCK:
        return max(spec.min_lot, float(math.floor(raw_lot)))

    floored = math.floor(raw_lot * 100.0) / 100.0
    return max(spec.min_lot, floored)


def required_currencies_for_symbols(symbols: list[str]) -> list[str]:
    """Verilen sembol listesi için ekonomik takvim/tatil gereken tekil para birimlerini döner."""
    seen: list[str] = []
    for sym in symbols:
        spec = infer_instrument_spec(sym)
        for raw in spec.currencies:
            ccy = "USD" if raw in ("XAU", "XAG", "WTI", "BRENT") else raw.upper()
            if ccy and ccy not in seen:
                seen.append(ccy)
    return seen


def required_countries_for_symbols(symbols: list[str]) -> list[str]:
    """Verilen sembol listesi için TradingView takvim ülke kodlarını (US, EU, GB, CH, AU...) döner."""
    countries: list[str] = []
    for ccy in required_currencies_for_symbols(symbols):
        for code in CURRENCY_TO_COUNTRIES.get(ccy, []):
            if code not in countries:
                countries.append(code)
    return countries or ["US", "EU", "GB", "JP", "TR"]
