"""Otopilot güvenlik kalkanları: Takvim, Haber (FairEconomy), Cooldown, Zone, Risk ve Çıkış."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.market_calendar import calendar_block
from app.backend.common.types import Direction, ShieldConfig
from app.backend.engine.news_calendar import EconomicCalendarService

# Geriye dönük uyumluluk: NewsGuard artık geçerli TLS'li TradingView EconomicCalendarService'tir.
NewsGuard = EconomicCalendarService


def evaluate_entry_shields(
    symbol: str,
    now_utc: datetime,
    shield_cfg: ShieldConfig,
    cooldowns: dict[str, str],
    traded_zones: dict[str, str],
    zone_key: str | None = None,
    news_guard: NewsGuard | None = None,
) -> tuple[str, str] | None:
    """
    Giriş kalkanlarını sırayla kontrol eder:
    1. Piyasa takvimi (rollover / hafta sonu / CME arası)
    2. Yüksek etkili ekonomik haber karartması
    3. Sembol yeniden giriş soğuma süresi (cooldown)
    4. Aynı bölgenin tekrar kullanılması (zone_key)
    """
    norm = normalize_symbol(symbol)

    if shield_cfg.calendar_guard_enabled:
        cal = calendar_block(
            norm,
            now_utc,
            block_holidays=shield_cfg.block_holidays,
            block_weekly_open=shield_cfg.block_weekly_open,
        )
        if cal is not None:
            return cal

    if shield_cfg.news_guard_enabled and news_guard is not None:
        news_blk = news_guard.blocks_symbol(
            norm,
            now_utc,
            before_min=shield_cfg.news_before_min,
            after_min=shield_cfg.news_after_min,
        )
        if news_blk is not None:
            return news_blk

    cd_iso = cooldowns.get(norm)
    if cd_iso:
        try:
            until = datetime.fromisoformat(cd_iso)
            if until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            if now_utc < until:
                rem_min = max(1, int((until - now_utc).total_seconds() // 60))
                return ("COOLDOWN", f"Yeniden giriş bekleme süresi ({rem_min} dk kaldı)")
        except ValueError:
            pass

    if zone_key and zone_key in traded_zones:
        try:
            used_at = datetime.fromisoformat(traded_zones[zone_key])
            if used_at.tzinfo is None:
                used_at = used_at.replace(tzinfo=timezone.utc)
            if now_utc < used_at + timedelta(hours=shield_cfg.zone_reuse_ttl_hours):
                return ("ZONE_USED", "Bu SMC bölgesinde daha önce işlem açıldı")
        except ValueError:
            pass

    return None


def evaluate_risk_locks(
    symbol: str,
    open_symbols: set[str],
    open_count: int,
    max_open_positions: int,
    autopilot_enabled: bool,
    circuit_locked: bool,
    manual: bool = False,
) -> tuple[str, str] | None:
    """
    Risk kilit sırası (Blueprint §7.3):
    AUTOPILOT_OFF (manuelde atlanır) -> SYMBOL_OPEN -> CIRCUIT -> MAX_POSITIONS
    """
    norm = normalize_symbol(symbol)
    if not manual and not autopilot_enabled:
        return ("AUTOPILOT_OFF", "Otopilot kapalı (sinyal üretildi, manuel açılabilir)")
    if norm in open_symbols:
        return ("SYMBOL_OPEN", f"{norm} için zaten açık pozisyon var")
    if circuit_locked:
        return ("CIRCUIT", "Günlük zarar limiti devre kesicisi aktif")
    if open_count >= max_open_positions:
        return ("MAX_POSITIONS", f"Maksimum açık pozisyon sınırına ulaşıldı ({max_open_positions})")
    return None


def evaluate_exit(
    direction: Direction,
    stop_loss: float,
    take_profit: float,
    price: float,
) -> tuple[str, float] | None:
    """
    Açık pozisyon çıkış kontrolü (Blueprint §8.2):
    - Önce SL kontrol edilir; dokunursa anlık fiyattan SL_HIT.
    - Sonra TP kontrol edilir; dokunursa TP seviyesinden TP1_HIT.
    """
    if direction == Direction.BUY:
        if price <= stop_loss:
            return ("SL_HIT", price)
        if price >= take_profit:
            return ("TP1_HIT", take_profit)
    elif direction == Direction.SELL:
        if price >= stop_loss:
            return ("SL_HIT", price)
        if price <= take_profit:
            return ("TP1_HIT", take_profit)
    return None
