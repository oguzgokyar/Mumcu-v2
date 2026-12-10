"""Saf piyasa takvimi ve resmi tatil kalkanı (canlı ve 4 yıllık backtest ortak).

Kurallar (Sinyalci Mumcu canlı paritesi + genişletilebilir yeni parite desteği):
- FX / Emtia / Endeks için günlük rollover (20:50–21:15 UTC) her zaman engellenir (`ROLLOVER`).
- Hafta sonu (Cuma 21:00 UTC → Pazar 21:00 UTC) ve CME günlük bakımı (`21:00–22:00 UTC`) engellenir (`MARKET_CLOSED`).
- Pazar haftalık açılışı (`17:00–19:00 America/New_York`, DST-duyarlı) `block_weekly_open=True` iken engellenir (`WEEKLY_OPEN`).
- Deterministik tam resmi tatiller (`HOLIDAY`): USD (NYSE/CME), GBP (UK), EUR (TARGET2), JPY (Japonya)
  + ek majörler CHF, AUD, CAD, NZD + plansız (`AD_HOC`) kapanışlar.
- Dinamik tatil katmanı (`market_holidays_cache.json`): yeni eklenen herhangi bir paritenin para birimi
  için ekonomik takvimden (`Holiday` olayları) çekilen güncel/plansız tatiller de otomatik kapsama girer.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.backend.common.instruments import infer_instrument_spec
from app.backend.common.types import AssetClass

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_HOLIDAYS_CACHE = PROJECT_ROOT / "data" / "historical" / "market_holidays_cache.json"

try:
    NY_TZ = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata yoksa güvenli UTC-5 fallback
    NY_TZ = timezone(timedelta(hours=-5))  # type: ignore[assignment]

# Plansız / tek seferlik resmi kapanışlar
AD_HOC: dict[str, dict[date, str]] = {
    "USD": {date(2025, 1, 9): "Ulusal yas (Carter)"},
    "GBP": {
        date(2022, 6, 2): "Jübile",
        date(2022, 6, 3): "Jübile",
        date(2022, 9, 19): "Kraliçe cenazesi",
        date(2023, 5, 8): "Taç giyme",
    },
}

# Dinamik tatil önbelleği (para birimi -> {YYYY-MM-DD: tatil adı})
_DYNAMIC_HOLIDAYS: dict[str, dict[str, str]] = {}
_DYNAMIC_CACHE_LOADED_PATH: str | None = None


def get_holidays_cache_path() -> Path:
    env_p = os.getenv("SMC_HOLIDAYS_CACHE")
    return Path(env_p) if env_p else DEFAULT_HOLIDAYS_CACHE


def _ensure_dynamic_holidays_loaded(force: bool = False) -> None:
    global _DYNAMIC_HOLIDAYS, _DYNAMIC_CACHE_LOADED_PATH
    path = get_holidays_cache_path()
    path_str = str(path)
    if not force and _DYNAMIC_CACHE_LOADED_PATH == path_str:
        return
    _DYNAMIC_CACHE_LOADED_PATH = path_str
    if not path.exists():
        _DYNAMIC_HOLIDAYS = {}
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        cleaned: dict[str, dict[str, str]] = {}
        if isinstance(raw, dict):
            for ccy, mapping in raw.items():
                if isinstance(mapping, dict):
                    cleaned[str(ccy).upper()] = {
                        str(d): str(name) for d, name in mapping.items()
                    }
        _DYNAMIC_HOLIDAYS = cleaned
    except Exception:
        _DYNAMIC_HOLIDAYS = {}


def register_dynamic_holidays(
    entries: list[dict[str, Any]],
    *,
    persist: bool = True,
) -> int:
    """
    Ekonomik takvimden gelen tatil kayıtlarını (`currency`, `date` YYYY-MM-DD, `title`)
    belleğe alır ve isteğe bağlı olarak yerel JSON önbelleğine atomik yazar.
    """
    _ensure_dynamic_holidays_loaded()
    added = 0
    for item in entries:
        ccy = str(item.get("currency") or "").strip().upper()
        day_str = str(item.get("date") or "").strip()[:10]
        title = str(item.get("title") or "Bank Holiday").strip()
        if not ccy or len(day_str) != 10:
            continue
        try:
            date.fromisoformat(day_str)
        except ValueError:
            continue
        bucket = _DYNAMIC_HOLIDAYS.setdefault(ccy, {})
        if day_str not in bucket:
            added += 1
        bucket[day_str] = title

    if persist and _DYNAMIC_HOLIDAYS:
        path = get_holidays_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(_DYNAMIC_HOLIDAYS, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        tmp.replace(path)
    return added


def dynamic_holidays_summary() -> dict[str, Any]:
    _ensure_dynamic_holidays_loaded()
    return {
        "currencies": sorted(_DYNAMIC_HOLIDAYS.keys()),
        "total_dates": sum(len(v) for v in _DYNAMIC_HOLIDAYS.values()),
        "cache_path": str(get_holidays_cache_path()),
    }


def _nth_weekday(y: int, m: int, weekday: int, n: int) -> date:
    """n. haftanın günü (weekday 0=Pzt); n=-1 → ayın son o günü."""
    if n > 0:
        d = date(y, m, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7)
        return d + timedelta(weeks=n - 1)
    d = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def easter(y: int) -> date:
    """Paskalya Pazarı (Anonymous Gregorian algoritması)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    return date(y, (h + l - 7 * m + 114) // 31, ((h + l - 7 * m + 114) % 31) + 1)


def _us_observed(d: date) -> date:
    return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d


def _next_monday_if_weekend(d: date) -> date:
    return d + timedelta(days=(7 - d.weekday()) % 7) if d.weekday() >= 5 else d


def _us(y: int) -> dict[date, str]:
    out: dict[date, str] = {}
    ny = date(y, 1, 1)
    if ny.weekday() != 5:  # NYSE: Cumartesiye denk gelen yılbaşı Cuma'ya kaydırılmaz
        out[_us_observed(ny)] = "Yılbaşı"
    out[_nth_weekday(y, 1, 0, 3)] = "Martin Luther King"
    out[_nth_weekday(y, 2, 0, 3)] = "Başkanlar Günü"
    out[easter(y) - timedelta(days=2)] = "Kutsal Cuma"
    out[_nth_weekday(y, 5, 0, -1)] = "Anma Günü"
    if y >= 2022:
        out[_us_observed(date(y, 6, 19))] = "Juneteenth"
    out[_us_observed(date(y, 7, 4))] = "Bağımsızlık Günü"
    out[_nth_weekday(y, 9, 0, 1)] = "İşçi Bayramı"
    out[_nth_weekday(y, 11, 3, 4)] = "Şükran Günü"
    out[_us_observed(date(y, 12, 25))] = "Noel"
    return out


def _uk(y: int) -> dict[date, str]:
    out: dict[date, str] = {}
    out[_next_monday_if_weekend(date(y, 1, 1))] = "Yılbaşı"
    e = easter(y)
    out[e - timedelta(days=2)] = "Kutsal Cuma"
    out[e + timedelta(days=1)] = "Paskalya Pazartesi"
    if y not in (2020,):
        out[_nth_weekday(y, 5, 0, 1)] = "Erken Mayıs"
    out[_nth_weekday(y, 5, 0, -1)] = "Bahar"
    out[_nth_weekday(y, 8, 0, -1)] = "Yaz"
    c = date(y, 12, 25)
    if c.weekday() == 5:
        out[date(y, 12, 27)], out[date(y, 12, 28)] = "Noel", "Boxing Day"
    elif c.weekday() == 6:
        out[date(y, 12, 26)], out[date(y, 12, 27)] = "Boxing Day", "Noel"
    elif c.weekday() == 4:
        out[c], out[date(y, 12, 28)] = "Noel", "Boxing Day"
    else:
        out[c], out[date(y, 12, 26)] = "Noel", "Boxing Day"
    return out


def _target2(y: int) -> dict[date, str]:
    e = easter(y)
    return {
        date(y, 1, 1): "Yılbaşı",
        e - timedelta(days=2): "Kutsal Cuma",
        e + timedelta(days=1): "Paskalya Pazartesi",
        date(y, 5, 1): "İşçi Bayramı",
        date(y, 12, 25): "Noel",
        date(y, 12, 26): "Noel 2. gün",
    }


def _jp_equinox(y: int, base: float) -> int:
    return int(base + 0.242194 * (y - 1980) - int((y - 1980) / 4))


def _jp(y: int) -> dict[date, str]:
    h: dict[date, str] = {
        date(y, 1, 1): "Yılbaşı",
        _nth_weekday(y, 1, 0, 2): "Reşit Olma Günü",
        date(y, 2, 11): "Ulusal Kuruluş",
        date(y, 3, _jp_equinox(y, 20.8431)): "İlkbahar ekinoksu",
        date(y, 4, 29): "Showa Günü",
        date(y, 5, 3): "Anayasa Günü",
        date(y, 5, 4): "Yeşil Gün",
        date(y, 5, 5): "Çocuk Günü",
        _nth_weekday(y, 9, 0, 3): "Yaşlılara Saygı",
        date(y, 9, _jp_equinox(y, 23.2488)): "Sonbahar ekinoksu",
        date(y, 11, 3): "Kültür Günü",
        date(y, 11, 23): "Emeğe Şükran",
    }
    if y >= 2020:
        h[date(y, 2, 23)] = "İmparatorun doğum günü"
    elif y <= 2018:
        h[date(y, 12, 23)] = "İmparatorun doğum günü"
    olympic = {
        2020: (date(2020, 7, 23), date(2020, 8, 10), date(2020, 7, 24)),
        2021: (date(2021, 7, 22), date(2021, 8, 8), date(2021, 7, 23)),
    }
    marine, mountain, sports = olympic.get(
        y, (_nth_weekday(y, 7, 0, 3), date(y, 8, 11), _nth_weekday(y, 10, 0, 2))
    )
    h[marine], h[mountain], h[sports] = "Deniz Günü", "Dağ Günü", "Spor Günü"
    for d in sorted(list(h)):
        if d.weekday() == 6:
            nxt = d + timedelta(days=1)
            while nxt in h:
                nxt += timedelta(days=1)
            h[nxt] = "İkame tatil"
    for d in sorted(list(h)):
        mid, nxt = d + timedelta(days=1), d + timedelta(days=2)
        if nxt in h and mid not in h and mid.weekday() != 6:
            h[mid] = "Vatandaş tatili"
    h[date(y, 1, 2)] = h.get(date(y, 1, 2), "Banka tatili")
    h[date(y, 1, 3)] = h.get(date(y, 1, 3), "Banka tatili")
    h[date(y, 12, 31)] = "Banka tatili"
    return h


def _chf(y: int) -> dict[date, str]:
    """İsviçre (SIX) ana resmi tatilleri."""
    e = easter(y)
    return {
        date(y, 1, 1): "Yılbaşı",
        date(y, 1, 2): "Berchtoldstag",
        e - timedelta(days=2): "Kutsal Cuma",
        e + timedelta(days=1): "Paskalya Pazartesi",
        e + timedelta(days=39): "Yükseliş Günü",
        e + timedelta(days=50): "Pentekost Pazartesi",
        date(y, 8, 1): "İsviçre Ulusal Günü",
        date(y, 12, 25): "Noel",
        date(y, 12, 26): "St. Stephen Günü",
    }


def _aud(y: int) -> dict[date, str]:
    """Avustralya (ASX) ana resmi tatilleri."""
    e = easter(y)
    return {
        _next_monday_if_weekend(date(y, 1, 1)): "Yılbaşı",
        _next_monday_if_weekend(date(y, 1, 26)): "Avustralya Günü",
        e - timedelta(days=2): "Kutsal Cuma",
        e + timedelta(days=1): "Paskalya Pazartesi",
        date(y, 4, 25): "Anzak Günü",
        _nth_weekday(y, 6, 0, 2): "Kralın Doğum Günü",
        _next_monday_if_weekend(date(y, 12, 25)): "Noel",
        _next_monday_if_weekend(date(y, 12, 26)): "Boxing Day",
    }


def _cad(y: int) -> dict[date, str]:
    """Kanada (TSX) ana resmi tatilleri."""
    e = easter(y)
    return {
        _next_monday_if_weekend(date(y, 1, 1)): "Yılbaşı",
        _nth_weekday(y, 2, 0, 3): "Aile Günü",
        e - timedelta(days=2): "Kutsal Cuma",
        _next_monday_if_weekend(date(y, 7, 1)): "Kanada Günü",
        _nth_weekday(y, 9, 0, 1): "İşçi Bayramı",
        _nth_weekday(y, 10, 0, 2): "Şükran Günü",
        _next_monday_if_weekend(date(y, 12, 25)): "Noel",
        _next_monday_if_weekend(date(y, 12, 26)): "Boxing Day",
    }


def _nzd(y: int) -> dict[date, str]:
    """Yeni Zelanda (NZX) ana resmi tatilleri."""
    e = easter(y)
    return {
        _next_monday_if_weekend(date(y, 1, 1)): "Yılbaşı",
        _next_monday_if_weekend(date(y, 1, 2)): "Yılbaşı 2. gün",
        _next_monday_if_weekend(date(y, 2, 6)): "Waitangi Günü",
        e - timedelta(days=2): "Kutsal Cuma",
        e + timedelta(days=1): "Paskalya Pazartesi",
        date(y, 4, 25): "Anzak Günü",
        _nth_weekday(y, 6, 0, 1): "Kralın Doğum Günü",
        _nth_weekday(y, 10, 0, 4): "İşçi Bayramı",
        _next_monday_if_weekend(date(y, 12, 25)): "Noel",
        _next_monday_if_weekend(date(y, 12, 26)): "Boxing Day",
    }


STATIC_HOLIDAY_BUILDERS = {
    "USD": _us,
    "GBP": _uk,
    "EUR": _target2,
    "JPY": _jp,
    "CHF": _chf,
    "AUD": _aud,
    "CAD": _cad,
    "NZD": _nzd,
}

SUPPORTED_STATIC_HOLIDAY_CURRENCIES = frozenset(STATIC_HOLIDAY_BUILDERS.keys())


@lru_cache(maxsize=256)
def _static_holidays(ccy: str, y: int) -> dict[date, str]:
    builder = STATIC_HOLIDAY_BUILDERS.get(ccy)
    out = dict(builder(y)) if builder else {}
    out.update({d: n for d, n in AD_HOC.get(ccy, {}).items() if d.year == y})
    return {d: n for d, n in out.items() if d.weekday() < 5 and d.year == y}


def holidays_for_currency(
    ccy: str,
    year: int,
    *,
    include_dynamic: bool = True,
) -> dict[date, str]:
    """İlgili para birimi için deterministik + dinamik tam tatil tarihlerini döner."""
    code = ccy.strip().upper()
    if code in ("XAU", "XAG", "WTI", "BRENT"):
        code = "USD"
    out = dict(_static_holidays(code, year))
    if include_dynamic:
        _ensure_dynamic_holidays_loaded()
        for day_str, title in _DYNAMIC_HOLIDAYS.get(code, {}).items():
            try:
                d = date.fromisoformat(day_str)
            except ValueError:
                continue
            if d.year == year and d.weekday() < 5:
                out.setdefault(d, title)
    return out


def _is_sunday_weekly_open_ny(dt_utc: datetime) -> bool:
    """Pazar 17:00–19:00 America/New_York haftalık açılış penceresi (DST-duyarlı)."""
    dt_ny = dt_utc.astimezone(NY_TZ)
    return dt_ny.weekday() == 6 and (17 * 60) <= (dt_ny.hour * 60 + dt_ny.minute) < (19 * 60)


def _holiday_match(
    currencies: list[str],
    dt_utc: datetime,
    *,
    include_dynamic: bool = True,
) -> tuple[str, str] | None:
    if not currencies:
        return None
    # Tatil kontrolü: USD/CAD piyasaları NY tarihine, diğerleri UTC tarihine göre
    seen: set[str] = set()
    for raw_ccy in currencies:
        ccy = raw_ccy.strip().upper()
        if ccy in ("XAU", "XAG", "WTI", "BRENT"):
            ccy = "USD"
        if not ccy or ccy in seen:
            continue
        seen.add(ccy)
        check_date = dt_utc.astimezone(NY_TZ).date() if ccy in ("USD", "CAD") else dt_utc.date()
        cal = holidays_for_currency(ccy, check_date.year, include_dynamic=include_dynamic)
        if check_date in cal:
            return (ccy, cal[check_date])
    return None


def calendar_block(
    symbol: str,
    now_utc: datetime,
    *,
    block_holidays: bool = True,
    block_weekly_open: bool = True,
    use_dynamic_holidays: bool = True,
) -> tuple[str, str] | None:
    """
    Zaman/takvim kuralı yeni emri engelliyorsa `(code, açıklama)`, izin veriyorsa `None` döner.
    """
    dt = now_utc.astimezone(timezone.utc) if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)
    spec = infer_instrument_spec(symbol)
    weekday = dt.weekday()  # 0=Pzt ... 4=Cuma, 5=Cmt, 6=Pazar
    minute_of_day = dt.hour * 60 + dt.minute

    # Hisse senetleri
    if spec.asset_class == AssetClass.STOCK:
        if weekday >= 5:
            return ("MARKET_CLOSED", "Hisse piyasası hafta sonu kapalı")
        if block_holidays:
            hol = _holiday_match(spec.currencies, dt, include_dynamic=use_dynamic_holidays)
            if hol is not None:
                return ("HOLIDAY", f"Resmi tatil ({hol[0]}: {hol[1]})")
        return None

    # Forex / Emtia / Endeks hafta sonu kuralı
    if weekday == 5:
        return ("MARKET_CLOSED", "Piyasa hafta sonu kapalı (Cumartesi)")
    if weekday == 4 and minute_of_day >= 21 * 60:
        return ("MARKET_CLOSED", "Piyasa Cuma kapanışında")
    if weekday == 6 and minute_of_day < 21 * 60:
        return ("MARKET_CLOSED", "Piyasa Pazar açılışından önce kapalı")

    # Pazar haftalık açılış koruması (17:00–19:00 NY — DST duyarlı)
    if block_weekly_open and _is_sunday_weekly_open_ny(dt):
        return ("WEEKLY_OPEN", "Haftalık açılış penceresi (Pazar 17:00-19:00 NY)")

    # Günlük rollover kuralı (20:50–21:15 UTC) — spread patlaması koruması
    if (20 * 60 + 50) <= minute_of_day < (21 * 60 + 15):
        return ("ROLLOVER", "Günlük rollover penceresi (20:50-21:15 UTC)")

    # Altın/Gümüş/Endeks CME kısa bakım arası (21:00-22:00 UTC hafta içi)
    if spec.asset_class in (AssetClass.COMMODITY, AssetClass.INDEX):
        if 21 * 60 <= minute_of_day < 22 * 60 and weekday in (0, 1, 2, 3):
            return ("MARKET_CLOSED", "CME günlük bakım arası (21:00-22:00 UTC)")

    # Resmi tam tatil kalkanı (deterministik + dinamik önbellek)
    if block_holidays:
        hol = _holiday_match(spec.currencies, dt, include_dynamic=use_dynamic_holidays)
        if hol is not None:
            return ("HOLIDAY", f"Resmi tatil ({hol[0]}: {hol[1]})")

    return None
