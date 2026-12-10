"""Sıfır look-ahead garantili SMC sarmalayıcısı ve grafik katmanı üreticisi.

smartmoneyconcepts paketini yalnızca kapanmış mumlar üzerinde çalıştırır,
onay gecikmesi kurallarını uygular ve Lightweight Charts için hazır overlay'ler üretir.
"""

from __future__ import annotations

import os
from typing import Any

import numpy as np
import pandas as pd

# Kütüphane kredi mesajını backend loglarında gizle
os.environ.setdefault("SMC_CREDIT", "0")

from smartmoneyconcepts import smc

from app.backend.common.types import OHLCVBar


def closed_only_bars(bars: list[OHLCVBar]) -> list[OHLCVBar]:
    """Yalnızca kapanmış mumları döndürür (sıfır look-ahead)."""
    return [b for b in bars if not b.is_open]


def bars_to_dataframe(bars: list[OHLCVBar]) -> pd.DataFrame:
    """OHLCVBar listesini smartmoneyconcepts uyumlu DataFrame'e çevirir."""
    if not bars:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    vols = [float(b.volume) for b in bars]
    # Tüm hacimler 0 ise smc.ob() bölme hatasını önlemek için birim hacim ata
    if not any(v > 0 for v in vols):
        vols = [1.0 for _ in bars]

    df = pd.DataFrame(
        {
            "open": [float(b.open) for b in bars],
            "high": [float(b.high) for b in bars],
            "low": [float(b.low) for b in bars],
            "close": [float(b.close) for b in bars],
            "volume": vols,
        },
        index=pd.DatetimeIndex([b.timestamp for b in bars]),
    )
    return df


def calculate_atr(bars: list[OHLCVBar], period: int = 14) -> list[float]:
    """Saf True Range basit hareketli ortalama (ATR)."""
    n = len(bars)
    if n == 0:
        return []
    tr = [0.0] * n
    tr[0] = bars[0].high - bars[0].low
    for i in range(1, n):
        prev_c = bars[i - 1].close
        tr[i] = max(
            bars[i].high - bars[i].low,
            abs(bars[i].high - prev_c),
            abs(bars[i].low - prev_c),
        )
    atr = [0.0] * n
    acc = 0.0
    for i in range(n):
        acc += tr[i]
        if i >= period:
            acc -= tr[i - period]
            atr[i] = acc / period
        else:
            atr[i] = acc / (i + 1)
    return atr


def compute_smc_overlays(
    bars: list[OHLCVBar],
    swing_length: int = 5,
    join_consecutive_fvg: bool = False,
    liquidity_range_pct: float = 0.01,
    max_zones: int = 24,
) -> dict[str, Any]:
    """
    Kapanmış mumlar üzerinden smartmoneyconcepts indikatörlerini hesaplar
    ve hem ham DataFrame'leri hem de grafik overlay JSON'larını döndürür.
    """
    closed = closed_only_bars(bars)
    n = len(closed)
    empty_overlays = {
        "fvgs": [],
        "obs": [],
        "bos_choch": [],
        "swings": [],
        "liquidity": [],
    }
    if n < max(15, swing_length * 2 + 3):
        return {
            "df": bars_to_dataframe(closed),
            "closed_bars": closed,
            "atr": calculate_atr(closed),
            "fvg_df": None,
            "swing_df": None,
            "bos_df": None,
            "ob_df": None,
            "liq_df": None,
            "overlays": empty_overlays,
        }

    df = bars_to_dataframe(closed)
    atr = calculate_atr(closed, period=14)
    times = [int(b.timestamp.timestamp()) for b in closed]
    last_time = times[-1]

    fvg_df = smc.fvg(df, join_consecutive=join_consecutive_fvg)
    swing_df = smc.swing_highs_lows(df, swing_length=swing_length)
    bos_df = smc.bos_choch(df, swing_df, close_break=True)
    ob_df = smc.ob(df, swing_df, close_mitigation=False)
    liq_df = smc.liquidity(df, swing_df, range_percent=liquidity_range_pct)

    # ---- Overlay: FVG (sadece onaylı: i + 1 < n) ----
    fvgs: list[dict[str, Any]] = []
    fvg_vals = fvg_df["FVG"].to_numpy()
    fvg_tops = fvg_df["Top"].to_numpy()
    fvg_bots = fvg_df["Bottom"].to_numpy()
    fvg_mits = fvg_df["MitigatedIndex"].to_numpy()
    for i in range(n - 1):  # i+1 kapanmış olmalı
        val = fvg_vals[i]
        if np.isnan(val):
            continue
        mit_raw = fvg_mits[i]
        mit_idx = int(mit_raw) if (not np.isnan(mit_raw) and mit_raw > 0) else 0
        mitigated = mit_idx > 0 and mit_idx < n
        end_t = times[mit_idx] if mitigated else last_time
        fvgs.append(
            {
                "kind": "fvg",
                "index": i,
                "confirmed_index": i + 1,
                "direction": "bullish" if val > 0 else "bearish",
                "start_time": times[i],
                "end_time": end_t,
                "top": float(fvg_tops[i]),
                "bottom": float(fvg_bots[i]),
                "mitigated": mitigated,
                "mitigated_index": mit_idx if mitigated else None,
                "label": "FVG+" if val > 0 else "FVG-",
            }
        )

    # ---- Overlay: Swings (sadece onaylı: i + swing_length < n) ----
    swings: list[dict[str, Any]] = []
    hl_vals = swing_df["HighLow"].to_numpy()
    hl_lvls = swing_df["Level"].to_numpy()
    for i in range(n):
        if i + swing_length >= n:
            break
        val = hl_vals[i]
        if np.isnan(val):
            continue
        swings.append(
            {
                "index": i,
                "confirmed_index": i + swing_length,
                "time": times[i],
                "direction": "high" if val > 0 else "low",
                "price": float(hl_lvls[i]),
                "label": "SH" if val > 0 else "SL",
            }
        )

    # ---- Overlay: BOS & CHoCH ----
    bos_choch: list[dict[str, Any]] = []
    bos_vals = bos_df["BOS"].to_numpy()
    choch_vals = bos_df["CHOCH"].to_numpy()
    bc_lvls = bos_df["Level"].to_numpy()
    bc_brk = bos_df["BrokenIndex"].to_numpy()
    for i in range(n):
        is_bos = not np.isnan(bos_vals[i])
        is_choch = not np.isnan(choch_vals[i])
        if not (is_bos or is_choch):
            continue
        brk_raw = bc_brk[i]
        if np.isnan(brk_raw):
            continue
        brk_idx = int(brk_raw)
        if brk_idx >= n or brk_idx <= i:
            continue
        kind = "bos" if is_bos else "choch"
        raw_dir = bos_vals[i] if is_bos else choch_vals[i]
        bos_choch.append(
            {
                "kind": kind,
                "index": i,
                "broken_index": brk_idx,
                "direction": "bullish" if raw_dir > 0 else "bearish",
                "start_time": times[i],
                "end_time": times[brk_idx],
                "price": float(bc_lvls[i]),
                "label": f"{kind.upper()} {'↑' if raw_dir > 0 else '↓'}",
            }
        )

    # ---- Overlay: Order Blocks ----
    obs: list[dict[str, Any]] = []
    ob_vals = ob_df["OB"].to_numpy()
    ob_tops = ob_df["Top"].to_numpy()
    ob_bots = ob_df["Bottom"].to_numpy()
    ob_mits = ob_df["MitigatedIndex"].to_numpy()
    ob_pct = ob_df["Percentage"].to_numpy()
    for i in range(n):
        val = ob_vals[i]
        if np.isnan(val):
            continue
        mit_raw = ob_mits[i]
        mit_idx = int(mit_raw) if (not np.isnan(mit_raw) and mit_raw > 0) else 0
        mitigated = mit_idx > 0 and mit_idx < n
        end_t = times[mit_idx] if mitigated else last_time
        obs.append(
            {
                "kind": "ob",
                "index": i,
                "direction": "bullish" if val > 0 else "bearish",
                "start_time": times[i],
                "end_time": end_t,
                "top": float(ob_tops[i]),
                "bottom": float(ob_bots[i]),
                "mitigated": mitigated,
                "mitigated_index": mit_idx if mitigated else None,
                "strength": float(ob_pct[i]) if not np.isnan(ob_pct[i]) else 0.0,
                "label": "OB+" if val > 0 else "OB-",
            }
        )

    # ---- Overlay: Liquidity ----
    liquidity: list[dict[str, Any]] = []
    liq_vals = liq_df["Liquidity"].to_numpy()
    liq_lvls = liq_df["Level"].to_numpy()
    liq_ends = liq_df["End"].to_numpy()
    liq_swept = liq_df["Swept"].to_numpy()
    for i in range(n):
        val = liq_vals[i]
        if np.isnan(val):
            continue
        end_raw = liq_ends[i]
        end_idx = int(end_raw) if (not np.isnan(end_raw) and 0 <= int(end_raw) < n) else n - 1
        swept_raw = liq_swept[i]
        swept_idx = int(swept_raw) if (not np.isnan(swept_raw) and 0 < int(swept_raw) < n) else None
        liquidity.append(
            {
                "kind": "liquidity",
                "index": i,
                "end_index": end_idx,
                "swept_index": swept_idx,
                "direction": "bullish" if val > 0 else "bearish",
                "start_time": times[i],
                "end_time": times[swept_idx if swept_idx is not None else end_idx],
                "price": float(liq_lvls[i]),
                "swept": swept_idx is not None,
                "label": "LIQ" if swept_idx is None else "SWEPT",
            }
        )

    # Grafik kalabalığını önlemek için en güncel bölgeleri koru (stratejiler tüm listeyi görebilir)
    overlays = {
        "fvgs": fvgs[-max_zones:],
        "obs": obs[-max_zones:],
        "bos_choch": bos_choch[-max_zones:],
        "swings": swings[-40:],
        "liquidity": liquidity[-max_zones:],
    }

    return {
        "df": df,
        "closed_bars": closed,
        "atr": atr,
        "fvg_df": fvg_df,
        "swing_df": swing_df,
        "bos_df": bos_df,
        "ob_df": ob_df,
        "liq_df": liq_df,
        "all_fvgs": fvgs,
        "all_obs": obs,
        "all_bos_choch": bos_choch,
        "all_swings": swings,
        "all_liquidity": liquidity,
        "overlays": overlays,
    }


SMC_SESSION_WINDOWS_UTC: dict[str, tuple[int, int]] = {
    "Sydney": (21 * 60, 6 * 60),
    "Tokyo": (0, 9 * 60),
    "London": (7 * 60, 16 * 60),
    "New York": (13 * 60, 22 * 60),
    "Asian kill zone": (0, 4 * 60),
    "London open kill zone": (6 * 60, 9 * 60),
    "New York kill zone": (11 * 60, 14 * 60),
    "london close kill zone": (14 * 60, 16 * 60),
}


def is_in_smc_session_utc(ts: Any, session: str) -> bool:
    """
    joshyattridge/smart-money-concepts smc.sessions() ile birebir aynı UTC zaman pencereleri.
    O(1) çalışır — hem canlı değerlendirme hem 4 yıllık backtest için sıfır gecikme sağlar.
    """
    if session == "All":
        return True
    minutes = int(ts.hour) * 60 + int(ts.minute)
    if session == "Killzones":
        return any(
            is_in_smc_session_utc(ts, kz)
            for kz in ("London open kill zone", "New York kill zone", "london close kill zone")
        )
    window = SMC_SESSION_WINDOWS_UTC.get(session)
    if window is None:
        return True
    start_m, end_m = window
    if start_m < end_m:
        return start_m <= minutes <= end_m
    return minutes >= start_m or minutes <= end_m


def compute_smc_previous_hl(df: pd.DataFrame, time_frame: str = "1D") -> pd.DataFrame | None:
    """smc.previous_high_low() güvenli, girdi-mutasyonsuz sarmalayıcısı."""
    if df is None or len(df) < 5:
        return None
    try:
        work = df.copy()
        if isinstance(work.index, pd.DatetimeIndex) and work.index.tz is not None:
            work.index = work.index.tz_convert("UTC").tz_localize(None)
        return smc.previous_high_low(work, time_frame=time_frame)
    except Exception:
        return None


def compute_smc_retracements(
    df: pd.DataFrame,
    swing_df: pd.DataFrame | None,
    swing_length: int = 5,
) -> pd.DataFrame | None:
    """
    smc.retracements() nedensel sarmalayıcısı.
    smc.swing_highs_lows() tarafından sona eklenen sentetik onaylanmamış swing'leri maskeler.
    """
    if df is None or swing_df is None or len(df) < max(10, swing_length * 2 + 2):
        return None
    n = len(df)
    causal_sw = swing_df.copy()
    cutoff = max(0, n - swing_length)
    if cutoff < n:
        causal_sw.iloc[cutoff:, causal_sw.columns.get_loc("HighLow")] = np.nan
        causal_sw.iloc[cutoff:, causal_sw.columns.get_loc("Level")] = np.nan
    try:
        return smc.retracements(df.copy(), causal_sw)
    except Exception:
        return None


def compute_smc_sessions(
    df: pd.DataFrame,
    session: str = "London open kill zone",
    start_time: str = "",
    end_time: str = "",
    time_zone: str = "UTC",
) -> pd.DataFrame | None:
    """smc.sessions() güvenli, girdi-mutasyonsuz sarmalayıcısı."""
    if df is None or len(df) == 0:
        return None
    try:
        return smc.sessions(
            df.copy(),
            session=session,
            start_time=start_time,
            end_time=end_time,
            time_zone=time_zone,
        )
    except Exception:
        return None


def build_smc_confluence_overlay_lines(
    bars: list[OHLCVBar],
    htf_timeframe: str = "1D",
    swing_length: int = 5,
) -> list[dict[str, Any]]:
    """
    ChartCanvas için joshyattridge/smart-money-concepts tabanlı HTF Previous High/Low
    ve onaylı Swing Equilibrium (%50) çizgi katmanlarını üretir.
    """
    closed = closed_only_bars(bars)
    if len(closed) < max(20, swing_length * 2 + 4):
        return []

    df = bars_to_dataframe(closed)
    times = [int(b.timestamp.timestamp()) for b in closed]
    lines: list[dict[str, Any]] = []

    phl = compute_smc_previous_hl(df, time_frame=htf_timeframe)
    if phl is not None and len(phl) == len(closed):
        ph_vals = phl["PreviousHigh"].to_numpy()
        pl_vals = phl["PreviousLow"].to_numpy()
        ph_pts = [
            {"time": times[i], "value": float(ph_vals[i])}
            for i in range(len(closed))
            if not np.isnan(ph_vals[i])
        ]
        pl_pts = [
            {"time": times[i], "value": float(pl_vals[i])}
            for i in range(len(closed))
            if not np.isnan(pl_vals[i])
        ]
        if ph_pts:
            lines.append(
                {
                    "id": f"smc_prev_high_{htf_timeframe}",
                    "label": f"Prev {htf_timeframe} High",
                    "color": "#f43f5e",
                    "lineWidth": 1,
                    "points": ph_pts,
                }
            )
        if pl_pts:
            lines.append(
                {
                    "id": f"smc_prev_low_{htf_timeframe}",
                    "label": f"Prev {htf_timeframe} Low",
                    "color": "#10b981",
                    "lineWidth": 1,
                    "points": pl_pts,
                }
            )

    # Son onaylı swing yüksek/düşük aralığının %50 Equilibrium (Discount/Premium sınırı) çizgisi
    swing_df = smc.swing_highs_lows(df, swing_length=swing_length)
    hl_vals = swing_df["HighLow"].to_numpy()
    hl_lvls = swing_df["Level"].to_numpy()
    last_hi: tuple[int, float] | None = None
    last_lo: tuple[int, float] | None = None
    n = len(closed)
    for i in range(n):
        if i + swing_length >= n:
            break
        if hl_vals[i] == 1:
            last_hi = (i, float(hl_lvls[i]))
        elif hl_vals[i] == -1:
            last_lo = (i, float(hl_lvls[i]))

    if last_hi is not None and last_lo is not None and last_hi[1] > last_lo[1]:
        eq = (last_hi[1] + last_lo[1]) * 0.5
        start_i = min(last_hi[0], last_lo[0])
        eq_pts = [{"time": times[i], "value": float(eq)} for i in range(start_i, n)]
        if len(eq_pts) >= 2:
            lines.append(
                {
                    "id": "smc_equilibrium_50",
                    "label": "Equilibrium 50%",
                    "color": "#a855f7",
                    "lineWidth": 1,
                    "points": eq_pts,
                }
            )

    return lines
