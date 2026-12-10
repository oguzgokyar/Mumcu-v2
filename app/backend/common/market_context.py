"""Stratejiler için zengin piyasa bağlamı:
1. Dinamik saatlik/seans spread modeli (sabit slippage yerine gerçekçi BID/ASK maliyeti)
2. ICT Seans / Killzone tespiti (Asya, Londra Açılış KZ, NY KZ, Londra Kapanış KZ)
3. PDH / PDL (Önceki Gün Yüksek / Düşük) seviyeleri ve kırılım durumu
4. DXY Ters Korelasyon & SMT Divergence (EURUSD / XAUUSD için)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.backend.common.instruments import infer_instrument_spec, normalize_symbol
from app.backend.common.types import AssetClass, OHLCVBar


def detect_session(now_utc: datetime) -> dict[str, Any]:
    """UTC saatine göre aktif ICT seansı ve Killzone durumunu döndürür."""
    dt = now_utc.astimezone(timezone.utc) if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)
    h = dt.hour + dt.minute / 60.0

    # ICT Killzones (UTC bazlı):
    # - Asian Killzone: 00:00 - 04:00 UTC
    # - London Open Killzone: 07:00 - 10:00 UTC
    # - New York Killzone (London-NY overlap): 12:00 - 15:00 UTC
    # - London Close Killzone: 15:00 - 17:00 UTC
    if 7.0 <= h < 10.0:
        return {"code": "LONDON_KZ", "label": "Londra Açılış Killzone", "killzone": True, "liquidity": "high"}
    if 12.0 <= h < 15.0:
        return {"code": "NY_KZ", "label": "New York Killzone", "killzone": True, "liquidity": "high"}
    if 15.0 <= h < 17.0:
        return {"code": "LONDON_CLOSE_KZ", "label": "Londra Kapanış KZ", "killzone": True, "liquidity": "medium"}
    if 0.0 <= h < 4.0:
        return {"code": "ASIAN_KZ", "label": "Asya Seansı", "killzone": False, "liquidity": "low"}
    if 10.0 <= h < 12.0:
        return {"code": "LONDON_MID", "label": "Londra Seansı", "killzone": False, "liquidity": "medium"}
    if 17.0 <= h < 21.0:
        return {"code": "NY_PM", "label": "NY Öğleden Sonra", "killzone": False, "liquidity": "medium"}
    return {"code": "OFF_SESSION", "label": "Düşük Likidite / Rollover", "killzone": False, "liquidity": "very_low"}


def estimate_spread_pips(symbol: str, now_utc: datetime) -> float:
    """
    Saat ve varlık sınıfına göre gerçekçi dinamik BID/ASK spread (pip cinsinden).
    Blueprint Invariant 2: sabit spread yerine seans/saat bazlı dinamik spread.
    """
    norm = normalize_symbol(symbol)
    spec = infer_instrument_spec(norm)
    dt = now_utc.astimezone(timezone.utc) if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)
    hour = dt.hour

    # Temel Londra-NY seansı spread değerleri (Biquote/ECN gözlemleriyle uyumlu)
    if "XAU" in norm:
        base = 1.4
    elif "XAG" in norm:
        base = 2.0
    elif norm == "EURUSD":
        base = 0.5
    elif norm in ("GBPUSD", "USDJPY"):
        base = 0.8
    elif spec.asset_class == AssetClass.INDEX:
        base = 1.5
    elif spec.asset_class == AssetClass.STOCK:
        base = 1.0
    else:
        base = 1.1

    # Saatlik likidite çarpanı
    if 7 <= hour < 16:
        mult = 1.0  # Londra & NY birleşimi — en dar spread
    elif 16 <= hour < 20:
        mult = 1.25  # NY kapanışa doğru
    elif hour in (20, 21, 22):
        mult = 2.8  # Rollover / likidite boşluğu
    else:
        mult = 1.6  # Asya / gece

    return round(base * mult, 2)


def compute_prev_day_hl(bars: list[OHLCVBar]) -> dict[str, Any] | None:
    """Kapanmış mumlardan Önceki Gün Yüksek (PDH) ve Düşük (PDL) seviyelerini ve kırılım durumunu hesaplar."""
    if len(bars) < 5:
        return None

    by_day: dict[str, list[OHLCVBar]] = {}
    for b in bars:
        day_key = b.timestamp.astimezone(timezone.utc).strftime("%Y-%m-%d")
        by_day.setdefault(day_key, []).append(b)

    days = sorted(by_day.keys())
    if len(days) < 2:
        return None

    prev_day_key = days[-2]
    curr_day_key = days[-1]
    prev_bars = by_day[prev_day_key]
    curr_bars = by_day[curr_day_key]

    pdh = max(b.high for b in prev_bars)
    pdl = min(b.low for b in prev_bars)
    curr_high = max(b.high for b in curr_bars)
    curr_low = min(b.low for b in curr_bars)
    last_close = curr_bars[-1].close

    return {
        "prev_day": prev_day_key,
        "pdh": round(pdh, 6),
        "pdl": round(pdl, 6),
        "pdh_broken": curr_high > pdh,
        "pdl_broken": curr_low < pdl,
        "position_vs_range": (
            "ABOVE_PDH" if last_close > pdh else ("BELOW_PDL" if last_close < pdl else "INSIDE_RANGE")
        ),
    }


def detect_smt_divergence(
    symbol: str,
    sym_bars: list[OHLCVBar],
    dxy_bars: list[OHLCVBar],
    lookback: int = 24,
) -> dict[str, Any] | None:
    """
    EURUSD / XAUUSD / GBPUSD ile DXY arasında Smart Money Technique (SMT) ters korelasyon ayrışması:
    - Boğa SMT: Parite yeni dip yaparken DXY yeni tepe yapamıyor (kurumsal alım ayrışması).
    - Ayı SMT: Parite yeni tepe yaparken DXY yeni dip yapamıyor (kurumsal satış ayrışması).
    """
    norm = normalize_symbol(symbol)
    if norm not in ("EURUSD", "XAUUSD", "GBPUSD", "XAGUSD"):
        return None
    if len(sym_bars) < lookback or len(dxy_bars) < lookback:
        return None

    # Ortak zaman damgalarıyla hizala
    dxy_by_ts = {int(b.timestamp.timestamp()): b for b in dxy_bars[-lookback * 2 :]}
    aligned: list[tuple[OHLCVBar, OHLCVBar]] = []
    for sb in sym_bars[-lookback * 2 :]:
        db = dxy_by_ts.get(int(sb.timestamp.timestamp()))
        if db is not None:
            aligned.append((sb, db))

    if len(aligned) < 12:
        return None

    aligned = aligned[-lookback:]
    mid = len(aligned) // 2
    first_half = aligned[:mid]
    second_half = aligned[mid:]

    sym_low_1 = min(a.low for a, _ in first_half)
    sym_low_2 = min(a.low for a, _ in second_half)
    sym_high_1 = max(a.high for a, _ in first_half)
    sym_high_2 = max(a.high for a, _ in second_half)

    dxy_high_1 = max(b.high for _, b in first_half)
    dxy_high_2 = max(b.high for _, b in second_half)
    dxy_low_1 = min(b.low for _, b in first_half)
    dxy_low_2 = min(b.low for _, b in second_half)

    dxy_last = aligned[-1][1].close
    dxy_first = aligned[0][1].close
    dxy_change_pct = round(((dxy_last - dxy_first) / dxy_first) * 100.0, 3) if dxy_first > 0 else 0.0

    # Ters korelasyon ayrışması
    if sym_low_2 < sym_low_1 and dxy_high_2 < dxy_high_1:
        signal = "BULLISH_SMT"
        summary = f"{norm} yeni dip yaparken DXY yeni tepe yapamadı (Boğa SMT)"
    elif sym_high_2 > sym_high_1 and dxy_low_2 > dxy_low_1:
        signal = "BEARISH_SMT"
        summary = f"{norm} yeni tepe yaparken DXY yeni dip yapamadı (Ayı SMT)"
    else:
        signal = "ALIGNED"
        summary = f"DXY ile normal ters korelasyon (DXY {dxy_change_pct:+.2f}%)"

    return {
        "pair": f"{norm} / DXY",
        "dxy_price": round(dxy_last, 3),
        "dxy_change_pct": dxy_change_pct,
        "signal": signal,
        "summary": summary,
    }
