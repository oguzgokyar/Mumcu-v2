"""Tek Kaynaklı AI İşlem & Sinyal Analiz Paketi Üreticisi (Single Source of Truth).

Backtest Stüdyosu (/api/v1/backtest/trades/{trade_uid}/dossier) ve
Sinyaller Sayfası (/api/v1/signals/dossier?kind=...&ref=...) aynı çekirdek
veri hazırlama, MFE/MAE hesaplama, causal anatomi (`build_strategy_chart_bundle`)
ve Türkçe Markdown prompt şablonundan beslenir.

Bir geliştirme (örn. seans/killzone bilgisi, SMC anatomi özeti veya prompt formatı)
burada yapıldığında hem Backtest hem Sinyaller sayfasına birebir yansır.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Literal

from app.backend.common.instruments import (
    calculate_trade_metrics,
    infer_instrument_spec,
    normalize_symbol,
)
from app.backend.common.market_context import detect_session
from app.backend.common.types import OHLCVBar
from app.backend.engine.chart_overlays import (
    TF_SECONDS,
    build_strategy_chart_bundle,
    load_cockpit_window_bars,
    load_htf_bars_for_strategies,
)

if TYPE_CHECKING:
    from app.backend.api.state import AppContext
    from app.backend.engine.backtest.engine import BacktestEngine

AnalysisMode = Literal[
    "backtest_trade",
    "live_position",
    "closed_trade",
    "active_signal",
    "historical_signal",
]

MODE_META: dict[AnalysisMode, tuple[str, str, str]] = {
    "backtest_trade": ("BACKTEST", "Backtest İşlemi", "Backtest İşlem Analizi"),
    "live_position": ("ETKİN İŞLEM", "Etkin (Açık) Paper İşlem", "Etkin İşlem Analizi"),
    "closed_trade": ("GEÇMİŞ İŞLEM", "Geçmiş (Kapanmış) Paper İşlem", "Geçmiş İşlem Analizi"),
    "active_signal": ("ETKİN SİNYAL", "Etkin (Aktif) Sinyal", "Etkin Sinyal Analizi"),
    "historical_signal": ("GEÇMİŞ SİNYAL", "Geçmiş / Sonuçlanmış Sinyal", "Geçmiş Sinyal Analizi"),
}

_EXIT_REASON_LABELS: dict[str, str] = {
    "TP1_HIT": "TP1 Hedefine Ulaştı",
    "TP_HIT": "Take Profit Hedefine Ulaştı",
    "SL_HIT": "Stop Loss Tetiklendi",
    "MANUAL_CLOSE": "Manuel Olarak Kapatıldı",
    "PANIC_CLOSE": "Acil Tümünü Kapat ile Kapatıldı",
    "EOD_CLOSE": "Dönem Sonu Kapanışı",
}

_SIGNAL_REASON_LABELS: dict[str, str] = {
    "TTL_EXPIRED": "Sinyal Geçerlilik Süresi Doldu",
    "PRICE_DRIFT": "Fiyat Giriş Bölgesinden Uzaklaştı",
    "SL_TOUCHED": "Emir Açılmadan SL Seviyesine Değdi",
    "TP_TOUCHED": "Emir Açılmadan TP Hedefine Ulaştı",
    "USER_DISMISSED": "Kullanıcı Tarafından Reddedildi",
}


def compute_bar_mfe_mae(
    bars: list[OHLCVBar],
    *,
    direction: str,
    entry_price: float,
    stop_loss: float,
    start_epoch: int,
    end_epoch: int | None = None,
    live_price: float | None = None,
) -> tuple[float | None, float | None, int]:
    """OHLCV penceresinden işlem/sinyal süresince görülen MFE ve MAE değerlerini (R cinsinden) hesaplar."""
    r_dist = abs(float(entry_price) - float(stop_loss))
    if r_dist <= 1e-9:
        return None, None, 0

    span_bars = [
        b
        for b in bars
        if int(b.timestamp.timestamp()) >= start_epoch
        and (end_epoch is None or int(b.timestamp.timestamp()) <= end_epoch)
    ]
    if not span_bars and (live_price is None or live_price <= 0):
        return None, None, 0

    highs = [float(b.high) for b in span_bars]
    lows = [float(b.low) for b in span_bars]
    if live_price is not None and live_price > 0:
        highs.append(float(live_price))
        lows.append(float(live_price))

    best_high = max(highs)
    worst_low = min(lows)
    dir_up = str(direction).upper() == "BUY"
    if dir_up:
        mfe_r = round(max(0.0, (best_high - entry_price) / r_dist), 2)
        mae_r = round(min(0.0, (worst_low - entry_price) / r_dist), 2)
    else:
        mfe_r = round(max(0.0, (entry_price - worst_low) / r_dist), 2)
        mae_r = round(min(0.0, (entry_price - best_high) / r_dist), 2)
    return mfe_r, mae_r, len(span_bars)


def sample_ohlcv_window(
    bars: list[OHLCVBar],
    *,
    start_epoch: int,
    end_epoch: int | None,
    digits: int,
    max_bars: int = 65,
) -> list[dict[str, Any]]:
    """OHLCV mumlarını pencere sınırına göre dilimler ve prompt uzunluğunu dengede tutar."""
    context_bars = [
        b
        for b in bars
        if int(b.timestamp.timestamp()) >= start_epoch
        and (end_epoch is None or int(b.timestamp.timestamp()) <= end_epoch)
    ]
    if not context_bars and bars:
        context_bars = bars[-min(len(bars), max_bars) :]

    if len(context_bars) > max_bars:
        step = max(1, len(context_bars) // max_bars)
        sampled = context_bars[::step]
        if context_bars[-1] not in sampled:
            sampled.append(context_bars[-1])
        context_bars = sampled

    return [
        {
            "time_utc": b.timestamp.strftime("%Y-%m-%d %H:%M"),
            "o": round(b.open, digits),
            "h": round(b.high, digits),
            "l": round(b.low, digits),
            "c": round(b.close, digits),
            "v": round(b.volume, 1),
        }
        for b in context_bars
    ]


def extract_anatomy_summary(
    decision: Any,
    overlays: dict[str, Any],
    *,
    fallback_reason: str | None = None,
    fallback_score: int | None = None,
    fallback_checklist: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`build_strategy_chart_bundle` çıktısından birincil kurulum anatomisini çıkarır."""
    checklist = (
        list(fallback_checklist)
        if fallback_checklist
        else (list(decision.checklist) if decision and getattr(decision, "checklist", None) else [])
    )
    score = (
        fallback_score
        if fallback_score is not None
        else (decision.score if decision is not None else None)
    )
    reason = (
        fallback_reason
        if fallback_reason
        else (decision.reason if decision is not None else None)
    )
    return {
        "decision_stage": decision.stage_code if decision is not None else None,
        "decision_score": score,
        "decision_reason": reason,
        "checklist": checklist,
        "primary_fvgs": [f for f in (overlays.get("fvgs") or []) if f.get("role") == "primary"],
        "primary_obs": [o for o in (overlays.get("obs") or []) if o.get("role") == "primary"],
        "primary_bos_choch": [b for b in (overlays.get("bos_choch") or []) if b.get("role") == "primary"],
        "primary_liquidity": [l for l in (overlays.get("liquidity") or []) if l.get("role") == "primary"],
    }


def _format_primary_smc_lines(anatomy: dict[str, Any], digits: int) -> list[str]:
    lines: list[str] = []
    for f in (anatomy.get("primary_fvgs") or [])[:3]:
        lines.append(
            f"- FVG ({f.get('direction', '-')}, {f.get('label', 'FVG')}): "
            f"`{round(float(f.get('bottom', 0)), digits)}` – `{round(float(f.get('top', 0)), digits)}`"
        )
    for o in (anatomy.get("primary_obs") or [])[:3]:
        lines.append(
            f"- OB ({o.get('direction', '-')}, {o.get('label', 'OB')}): "
            f"`{round(float(o.get('bottom', 0)), digits)}` – `{round(float(o.get('top', 0)), digits)}`"
        )
    for b in (anatomy.get("primary_bos_choch") or [])[:3]:
        lines.append(
            f"- {str(b.get('kind', 'BOS')).upper()} ({b.get('direction', '-')}, {b.get('label', '')}): "
            f"`{round(float(b.get('price', 0)), digits)}`"
        )
    for lq in (anatomy.get("primary_liquidity") or [])[:3]:
        swept_txt = "süpürüldü" if lq.get("swept") else "aktif"
        lines.append(
            f"- Likidite ({lq.get('label', 'Liq')}, {swept_txt}): "
            f"`{round(float(lq.get('price', 0)), digits)}`"
        )
    return lines


def _build_analysis_directives(
    mode: AnalysisMode,
    *,
    trade: dict[str, Any],
) -> list[str]:
    """Kaydın geçmiş veya etkin olmasına göre Bölüm 5 analiz yönlendirmelerini üretir."""
    mfe = trade.get("mfe_r")
    mae = trade.get("mae_r")
    mfe_txt = f"+{mfe}R" if mfe is not None else "-"
    mae_txt = f"{mae}R" if mae is not None else "-"

    if mode == "backtest_trade":
        return [
            "1. Giriş zamanlaması ve yapısal bağlam doğru muydu?",
            f"2. SL/TP yerleşimi MFE (`{mfe_txt}`) ve MAE (`{mae_txt}`) ışığında optimal miydi?",
            "3. Bu işlem kazanan/kaybeden olarak strateji kurallarında hangi somut iyileştirmeye işaret ediyor?",
        ]

    if mode == "live_position":
        cur_r = trade.get("r_multiple")
        cur_r_txt = f"{'+' if (cur_r or 0) >= 0 else ''}{cur_r}R" if cur_r is not None else "-"
        return [
            f"1. Giriş anındaki kurulum kalitesi ve şu ana kadarki fiyat tepkisi (güncel `{cur_r_txt}`, anlık MFE `{mfe_txt}` / MAE `{mae_txt}`) işlem tezini hâlâ destekliyor mu?",
            "2. **Pozisyon Yönetimi:** Güncel fiyat aksiyonu ve yapısal seviyeler ışığında pozisyonu tutmak, stop'u başabaşa (BE) çekmek, kısmi kâr almak veya erken kapatmak seçeneklerinden hangisi daha mantıklı?",
            "3. Pozisyonu geçersiz kılacak en yakın risk veya yapısal engel seviyesi nedir?",
        ]

    if mode == "closed_trade":
        exit_lbl = trade.get("exit_reason_label") or trade.get("exit_reason") or "KAPANDI"
        return [
            "1. Giriş zamanlaması, sinyal kalitesi ve gerçek piyasa yürütmesi tutarlı mıydı?",
            f"2. SL/TP yerleşimi ve çıkış zamanlaması (`{exit_lbl}`), işlem süresince görülen MFE (`{mfe_txt}`) / MAE (`{mae_txt}`) ve kapanış sonrası fiyat hareketi ışığında optimal miydi?",
            "3. Canlı/paper yürütme ve strateji kuralı açısından çıkarılacak somut iyileştirme nedir?",
        ]

    if mode == "active_signal":
        return [
            "1. **Giriş Değerlendirmesi:** Bu etkin sinyali şu an işleme almak mı, ek teyit beklemek mi yoksa pas geçmek mi daha mantıklı?",
            f"2. Güncel fiyatın planlanan giriş, SL ve TP1 seviyelerine göre konumu (fırsat kaçtı mı, retest sürüyor mu, efektif R:R hâlâ cazip mi? · Sinyal sonrası MFE `{mfe_txt}` / MAE `{mae_txt}`) nasıl görünüyor?",
            "3. Bu kurulumu bozabilecek en yakın geçersizleşme (invalidation) senaryosu ve dikkat edilmesi gereken riskler nelerdir?",
        ]

    # historical_signal
    inv_txt = trade.get("invalidation_label") or trade.get("exit_reason") or trade.get("status") or "SONUÇLANDI"
    return [
        f"1. Sinyal oluştuğu anda kaliteli bir kurulum muydu ve sonuçlanma/iptal durumu (`{inv_txt}`) piyasa akışına göre haklı mıydı?",
        f"2. Sinyal sonrası oluşan mumlarda fiyat önce TP1 hedefine mi yoksa SL seviyesine mi yöneldi (MFE `{mfe_txt}` / MAE `{mae_txt}` ışığında kaçırılan fırsat mıydı, yoksa kalkan/iptal doğru koruma mı sağladı)?",
        "3. Sinyal geçerlilik süresi (TTL), fiyat kayması (drift) kalkanı veya giriş koşulu açısından strateji/kalkan ayarlarında ne iyileştirilebilir?",
    ]


def render_ai_dossier_prompt(dossier: dict[str, Any], *, digits: int) -> str:
    """Tüm analiz modları için tek şablonlu Türkçe AI Analiz Promptu üretir."""
    mode: AnalysisMode = dossier["analysis_mode"]
    _, lifecycle_label, title_prefix = MODE_META[mode]
    uid = dossier["trade_uid"]
    sym = dossier["symbol"]
    tf = str(dossier["timeframe"]).upper()
    tr = dossier["trade"]
    anatomy = dossier["anatomy"]
    session = dossier.get("session") or {}
    session_txt = (
        f"{session.get('label', '-')} ({'Killzone Aktif' if session.get('killzone') else 'Killzone Dışı'})"
        if session
        else "-"
    )

    mfe_txt = f"+{tr['mfe_r']}R" if tr.get("mfe_r") is not None else "-"
    mae_txt = f"{tr['mae_r']}R" if tr.get("mae_r") is not None else "-"

    summary_lines: list[str] = [
        f"- **Unik Kimlik:** `{uid}`",
        f"- **Kayıt Durumu:** {lifecycle_label} (`{dossier['lifecycle_status']}`)",
        f"- **Enstrüman / Zaman Dilimi:** `{sym}` · `{tf}` · Seans: {session_txt}",
        f"- **Strateji:** {dossier['strategy_name']} (`{dossier['strategy_id']}`)",
        f"- **SL / TP Politikası:** {dossier['sl_tp_policy']}",
    ]

    if mode == "backtest_trade":
        summary_lines.append(
            f"- **Yön & Sonuç:** `{tr['direction']}` → `{tr['exit_reason']}` | "
            f"Net PnL: `${tr['pnl']}` ({tr['r_multiple']}R) | "
            f"Brüt: `${tr.get('gross_pnl', tr['pnl'])}` · Komisyon: `${tr.get('fee', 0)}`"
        )
        summary_lines.append(
            f"- **Fiyatlar:** Giriş `{tr['entry_price']}` → Çıkış `{tr['exit_price']}` | "
            f"SL `{tr['stop_loss']}` | TP `{tr['take_profit']}` "
            f"(Planlanan `{tr['planned_rr']}R`, Risk `{tr['risk_pips']} pip`)"
        )
        summary_lines.append(
            f"- **Zaman:** {tr['entry_time_utc']} → {tr['exit_time_utc']} "
            f"({tr['duration_hours']} saat · {tr.get('hold_bars', '-')} mum)"
        )
    elif mode == "live_position":
        pnl_val = float(tr.get("unrealized_pnl", tr.get("pnl", 0.0)) or 0.0)
        pnl_sign = "+" if pnl_val >= 0 else ""
        r_val = tr.get("r_multiple", 0.0)
        r_sign = "+" if (r_val or 0) >= 0 else ""
        cur_px = tr.get("current_price", tr["entry_price"])
        summary_lines.append(
            f"- **Yön & Anlık Durum:** `{tr['direction']}` (AÇIK POZİSYON) | "
            f"Yüzen PnL: `{pnl_sign}${pnl_val:.2f}` (`{r_sign}{r_val}R`) | Lot: `{tr.get('lot_size', '-')}`"
        )
        summary_lines.append(
            f"- **Fiyatlar:** Giriş `{tr['entry_price']}` · Güncel Canlı Fiyat `{cur_px}` | "
            f"SL `{tr['stop_loss']}` | TP `{tr['take_profit']}` "
            f"(Planlanan `{tr['planned_rr']}R`, Risk `{tr['risk_pips']} pip`)"
        )
        summary_lines.append(
            f"- **Zaman:** Giriş {tr['entry_time_utc']} → Devam ediyor "
            f"({tr['duration_hours']} saat · {tr.get('hold_bars', '-')} mum)"
        )
    elif mode == "closed_trade":
        pnl_val = float(tr.get("pnl", 0.0) or 0.0)
        pnl_sign = "+" if pnl_val >= 0 else ""
        r_val = tr.get("r_multiple", 0.0)
        r_sign = "+" if (r_val or 0) >= 0 else ""
        exit_lbl = tr.get("exit_reason_label") or tr.get("exit_reason") or "CLOSED"
        summary_lines.append(
            f"- **Yön & Sonuç:** `{tr['direction']}` → `{exit_lbl}` | "
            f"Net PnL: `{pnl_sign}${pnl_val:.2f}` (`{r_sign}{r_val}R`) | Lot: `{tr.get('lot_size', '-')}`"
        )
        summary_lines.append(
            f"- **Fiyatlar:** Giriş `{tr['entry_price']}` → Çıkış `{tr['exit_price']}` | "
            f"SL `{tr['stop_loss']}` | TP `{tr['take_profit']}` "
            f"(Planlanan `{tr['planned_rr']}R`, Risk `{tr['risk_pips']} pip`)"
        )
        summary_lines.append(
            f"- **Zaman:** {tr['entry_time_utc']} → {tr['exit_time_utc']} "
            f"({tr['duration_hours']} saat · {tr.get('hold_bars', '-')} mum)"
        )
    elif mode == "active_signal":
        cur_px = tr.get("current_price")
        dist_pips = tr.get("distance_to_entry_pips")
        cur_txt = (
            f" · Güncel Canlı Fiyat `{cur_px}` (Girişe mesafe `{dist_pips} pip`)"
            if cur_px is not None
            else ""
        )
        tp2_txt = f" · TP2 `{tr['take_profit_2']}`" if tr.get("take_profit_2") else ""
        exp_txt = f" · Geçerlilik Sonu: {tr['expires_at_utc']}" if tr.get("expires_at_utc") else ""
        summary_lines.append(
            f"- **Yön & Sinyal Durumu:** `{tr['direction']}` · `ACTIVE` (Henüz emir açılmamış) | "
            f"Skor: `{tr.get('score', '-')}/100`"
        )
        summary_lines.append(
            f"- **Seviyeler:** Planlanan Giriş `{tr['entry_price']}`{cur_txt} | "
            f"SL `{tr['stop_loss']}` | TP1 `{tr['take_profit']}`{tp2_txt} "
            f"(Planlanan `{tr['planned_rr']}R`, Risk `{tr['risk_pips']} pip`)"
        )
        summary_lines.append(
            f"- **Zaman:** Sinyal Oluşumu {tr['entry_time_utc']}{exp_txt} "
            f"(Geçen süre: {tr['duration_hours']} saat)"
        )
    else:
        # historical_signal
        inv_lbl = tr.get("invalidation_label") or tr.get("exit_reason") or tr.get("status")
        tp2_txt = f" · TP2 `{tr['take_profit_2']}`" if tr.get("take_profit_2") else ""
        linked_txt = f" | İlişkili İşlem: {tr['linked_trade_summary']}" if tr.get("linked_trade_summary") else ""
        summary_lines.append(
            f"- **Yön & Sonuçlanma:** `{tr['direction']}` · `{tr.get('status', 'CLOSED')}` ({inv_lbl}) | "
            f"Skor: `{tr.get('score', '-')}/100`{linked_txt}"
        )
        summary_lines.append(
            f"- **Seviyeler:** Planlanan Giriş `{tr['entry_price']}` | "
            f"SL `{tr['stop_loss']}` | TP1 `{tr['take_profit']}`{tp2_txt} "
            f"(Planlanan `{tr['planned_rr']}R`, Risk `{tr['risk_pips']} pip`)"
        )
        end_txt = f" → Kapanış {tr['exit_time_utc']}" if tr.get("exit_time_utc") else ""
        summary_lines.append(f"- **Zaman:** Sinyal Oluşumu {tr['entry_time_utc']}{end_txt}")

    summary_lines.append(f"- **MFE / MAE:** En iyi `{mfe_txt}` / En kötü `{mae_txt}`")
    if tr.get("score") is not None and mode in ("live_position", "closed_trade"):
        summary_lines.append(f"- **Sinyal Skoru:** `{tr['score']}/100`")
    summary_lines.append(f"- **Giriş / Kurulum Gerekçesi:** {tr.get('reason') or '-'}")

    tags_list = dossier.get("tags") or []
    note_str = str(dossier.get("note") or "").strip()
    if mode == "backtest_trade" or tags_list or note_str:
        tags_txt = ", ".join(tags_list) if tags_list else "Yok"
        note_txt = note_str if note_str else "Yok"
        summary_lines.append(f"- **Kullanıcı Etiketleri:** {tags_txt} | **Not:** {note_txt}")

    audit_events = dossier.get("audit_timeline") or []
    if audit_events:
        timeline_str = " → ".join(
            f"[{str(ev.get('ts', ''))[11:16]} UTC] {ev.get('summary', '')}"
            for ev in audit_events[-5:]
        )
        summary_lines.append(f"- **Olay Zaman Çizelgesi:** {timeline_str}")

    checklist_md = "\n".join(
        f"- [{'✓' if c.get('ok') else '✗'}] {c.get('step')}: {c.get('detail')}"
        for c in (anatomy.get("checklist") or [])
    ) or "- (Kontrol listesi kaydı yok)"

    smc_lines = _format_primary_smc_lines(anatomy, digits)
    smc_block = (
        "\n\n### Birincil Yapısal Katmanlar (Giriş Anı Causal)\n" + "\n".join(smc_lines)
        if smc_lines
        else ""
    )

    bars_md = "\n".join(
        f"| {r['time_utc']} | {r['o']} | {r['h']} | {r['l']} | {r['c']} | {r['v']} |"
        for r in dossier["ohlcv_window"]
    )

    directives = _build_analysis_directives(mode, trade=tr)
    directives_md = "\n".join(directives)

    role_intro = (
        "Aşağıdaki aktif/canlı kaydı bir kantitatif strateji ve risk yönetimi uzmanı gibi "
        "mevcut piyasa koşullarına göre değerlendir."
        if dossier.get("is_live")
        else "Aşağıdaki kaydı bir kantitatif strateji uzmanı gibi derinlemesine analiz et."
    )

    return (
        f"# {title_prefix} — `{uid}`\n\n"
        f"{role_intro}\n\n"
        f"## 1. Özet\n"
        f"{chr(10).join(summary_lines)}\n\n"
        f"## 2. Strateji Parametreleri\n"
        f"```json\n{json.dumps(dossier['strategy_params'], ensure_ascii=False, indent=2)}\n```\n\n"
        f"## 3. Giriş Anı Kurulum Kontrol Listesi\n"
        f"{checklist_md}{smc_block}\n\n"
        f"## 4. Çevre OHLCV Mumları ({len(dossier['ohlcv_window'])} mum · {tf})\n"
        f"| Zaman (UTC) | Open | High | Low | Close | Vol |\n"
        f"|---|---:|---:|---:|---:|---:|\n"
        f"{bars_md}\n\n"
        f"## 5. Senden Beklenen Analiz\n"
        f"{directives_md}\n"
    )


def build_ai_dossier_payload(
    *,
    mode: AnalysisMode,
    source_type: Literal["backtest", "signals"],
    lifecycle_status: str,
    is_live: bool,
    item_uid: str,
    symbol: str,
    timeframe: str,
    strategy_id: str,
    strategy_name: str,
    sl_tp_policy: str,
    strategy_params: dict[str, Any],
    trade_data: dict[str, Any],
    entry_epoch: int,
    anatomy: dict[str, Any],
    ohlcv_window: list[dict[str, Any]],
    digits: int,
    run_id: str | None = None,
    tags: list[str] | None = None,
    note: str = "",
    audit_timeline: list[dict[str, Any]] | None = None,
    top_level_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ortak dossier JSON yapısını + Türkçe AI promptunu tek noktadan üretir."""
    badge, lifecycle_label, _ = MODE_META[mode]
    entry_dt = datetime.fromtimestamp(entry_epoch, tz=timezone.utc)
    session = detect_session(entry_dt)

    dossier: dict[str, Any] = {
        "trade_uid": item_uid,
        "run_id": run_id or "",
        "source_type": source_type,
        "analysis_mode": mode,
        "lifecycle_status": lifecycle_status,
        "lifecycle_badge": badge,
        "lifecycle_label": lifecycle_label,
        "is_live": is_live,
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "sl_tp_policy": sl_tp_policy,
        "strategy_params": strategy_params,
        "session": session,
        "trade": trade_data,
        "anatomy": anatomy,
        "tags": list(tags or []),
        "note": str(note or ""),
        "audit_timeline": list(audit_timeline or []),
        "ohlcv_window": ohlcv_window,
    }

    ai_prompt = render_ai_dossier_prompt(dossier, digits=digits)
    out: dict[str, Any] = {
        "source_type": source_type,
        "analysis_mode": mode,
        "is_live": is_live,
        "strategy_id": strategy_id,
        "dossier": dossier,
        "ai_prompt": ai_prompt,
    }
    if top_level_extra:
        out.update(top_level_extra)
    return out


# =====================================================================
# Adaptör 1: Backtest İşlemi -> Ortak AI Dossier
# =====================================================================


async def build_backtest_trade_dossier(
    engine: "BacktestEngine",
    trade_uid: str,
    bars_before: int = 25,
    bars_after: int = 10,
) -> dict[str, Any]:
    """Backtest `trade_uid` kaydını ortak AI dossier çekirdeğiyle paketler."""
    found = engine.db.find_backtest_trade_by_uid(trade_uid)
    if found is None:
        raise KeyError(f"İşlem bulunamadı: {trade_uid}")
    run_data, strat_res, trade = found
    run_id = str(run_data["run_id"])
    sid = str(strat_res["strategy_id"])
    sym = normalize_symbol(str(trade.get("symbol") or run_data.get("primary_symbol") or run_data["symbol"]))
    tf = str(trade.get("timeframe") or strat_res.get("timeframe") or run_data.get("primary_timeframe") or "1h").lower()
    entry_t = int(trade["entry_time"])
    exit_t = int(trade["exit_time"])
    align = str((run_data.get("data_health") or {}).get("candle_align") or "ny_close")
    tf_sec = TF_SECONDS.get(tf, 3600)

    pad_start = datetime.fromtimestamp(entry_t - tf_sec * (bars_before + 220), tz=timezone.utc)
    win_start_t = entry_t - tf_sec * bars_before
    win_end_t = exit_t + tf_sec * bars_after
    win_end_dt = datetime.fromtimestamp(win_end_t, tz=timezone.utc)

    bars_padded: list[OHLCVBar] = []
    try:
        bars_padded, _ = await engine.router.archive.load_bars(
            symbol=sym,
            timeframe=tf,
            start_date=pad_start,
            end_date=win_end_dt,
            auto_sync=False,
            stitch_live=True,
            session_align="utc" if align == "utc" else "ny_close",
        )
    except Exception:
        bars_padded = []

    if not bars_padded:
        tf_chart = (run_data.get("timeframe_charts") or {}).get(tf) or {}
        raw_bars = tf_chart.get("bars") or run_data.get("bars") or []
        bars_padded = [
            OHLCVBar(
                symbol=sym,
                timeframe=tf,
                timestamp=datetime.fromtimestamp(int(b["time"]), tz=timezone.utc),
                open=float(b["open"]),
                high=float(b["high"]),
                low=float(b["low"]),
                close=float(b["close"]),
                volume=float(b.get("volume", 0.0)),
            )
            for b in raw_bars
        ]

    strat = engine.registry.get(sid)
    params = dict(strat_res.get("params") or {})
    req_payload = engine.db.get_backtest_request(run_id) or {}
    tp_r_mult = float(req_payload.get("tp_r_multiple", 2.0) or 2.0)

    entry_decision = None
    entry_overlays: dict[str, Any] = {}
    if strat is not None and bars_padded:
        htf_bars = await load_htf_bars_for_strategies(
            engine.router,
            symbol=sym,
            strategies_with_params=[(strat, params)],
            is_live=False,
            anchor_start_epoch=entry_t,
            anchor_end_epoch=entry_t,
        )
        entry_decision, entry_overlays = await asyncio.to_thread(
            build_strategy_chart_bundle,
            strat,
            symbol=sym,
            timeframe=tf,
            bars=bars_padded,
            live_price=None,
            tp_r_multiple=tp_r_mult,
            params=params,
            cutoff_time=entry_t - 1,
            visible_start_time=win_start_t,
            htf_bars=htf_bars or None,
        )

    spec = infer_instrument_spec(sym)
    ohlcv_window = sample_ohlcv_window(
        bars_padded,
        start_epoch=win_start_t,
        end_epoch=win_end_t,
        digits=spec.digits,
    )

    entry_iso = datetime.fromtimestamp(entry_t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    exit_iso = datetime.fromtimestamp(exit_t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    dur_hours = round(max(0, exit_t - entry_t) / 3600.0, 2)
    risk_pts = abs(float(trade["entry_price"]) - float(trade["stop_loss"]))
    reward_pts = abs(float(trade["take_profit"]) - float(trade["entry_price"]))
    planned_rr = round(reward_pts / risk_pts, 2) if risk_pts > 0 else 0.0

    anatomy = extract_anatomy_summary(
        entry_decision,
        entry_overlays,
        fallback_reason=trade.get("reason"),
    )

    trade_data = {
        **trade,
        "entry_time_utc": entry_iso,
        "exit_time_utc": exit_iso,
        "duration_hours": dur_hours,
        "planned_rr": planned_rr,
        "risk_pips": round(risk_pts / spec.pip_size, 1) if spec.pip_size > 0 else 0.0,
    }

    return build_ai_dossier_payload(
        mode="backtest_trade",
        source_type="backtest",
        lifecycle_status="CLOSED",
        is_live=False,
        item_uid=str(trade["trade_uid"]),
        symbol=sym,
        timeframe=tf,
        strategy_id=sid,
        strategy_name=str(strat_res["strategy_name"]),
        sl_tp_policy=str(strat_res.get("sl_tp_label") or f"Yapısal / {tp_r_mult:g}R"),
        strategy_params=params,
        trade_data=trade_data,
        entry_epoch=entry_t,
        anatomy=anatomy,
        ohlcv_window=ohlcv_window,
        digits=spec.digits,
        run_id=run_id,
        tags=list(trade.get("tags") or []),
        note=str(trade.get("note") or ""),
        top_level_extra={
            "run_id": run_id,
            "trade_id": int(trade["id"]),
        },
    )


# =====================================================================
# Adaptör 2: Sinyaller Sayfası (Etkin/Geçmiş İşlem & Etkin/Geçmiş Sinyal)
# =====================================================================


async def build_signal_item_dossier(
    ctx: "AppContext",
    *,
    kind: str,
    ref: str,
    bars_before: int = 25,
    bars_after: int = 15,
) -> dict[str, Any]:
    """Sinyaller sayfasındaki etkin/geçmiş işlem veya sinyali ortak AI dossier çekirdeğiyle paketler."""
    req_kind = kind.strip().lower()
    clean_ref = ref.strip()

    trade = None
    sig = None

    if req_kind in ("trade", "position"):
        trade = ctx.db.get_trade_by_ref(clean_ref)
        if trade is None:
            sig = ctx.db.get_signal_by_ref(clean_ref)
    else:
        sig = ctx.db.get_signal_by_ref(clean_ref)
        if sig is None:
            trade = ctx.db.get_trade_by_ref(clean_ref)

    if trade is None and sig is None:
        raise KeyError(f"İşlem veya sinyal bulunamadı: {clean_ref}")

    ap_cfg = ctx.autopilot.get_autopilot_config()
    now_dt = ctx.clock.now()
    now_ep = int(now_dt.timestamp())

    # ---------- Durum A: Etkin (OPEN) veya Geçmiş (CLOSED) Paper İşlem ----------
    if trade is not None:
        is_live = trade.status == "OPEN"
        mode: AnalysisMode = "live_position" if is_live else "closed_trade"
        linked_sig = ctx.db.get_signal_by_ref(trade.signal_uid)
        norm = normalize_symbol(trade.symbol)
        spec = infer_instrument_spec(norm)
        sid = trade.strategy_id
        tf = (trade.timeframe or "15m").lower()
        tf_sec = TF_SECONDS.get(tf, 900)

        entry_ep = int(trade.entry_time.timestamp())
        exit_ep = int(trade.exit_time.timestamp()) if trade.exit_time else None

        bars_padded, visible_bars, _ = await load_cockpit_window_bars(
            ctx.router,
            symbol=norm,
            timeframe=tf,
            entry_epoch=entry_ep,
            exit_epoch=exit_ep,
            is_live=is_live,
            bars_before=bars_before,
            bars_after=bars_after,
        )

        # Açık pozisyonda canlı fiyat & yüzen PnL/R bilgisi
        live_px: float | None = None
        unrealized_pnl: float | None = None
        sl_risk_usd = 0.0
        r_mult = 0.0

        if is_live:
            open_by_id = {t.id: t for t in ctx.autopilot.enrich_open_trades() if t.id is not None}
            enriched = open_by_id.get(trade.id) if trade.id is not None else None
            tick = await ctx.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True)
            if enriched is not None:
                live_px = enriched.current_price
                unrealized_pnl = enriched.unrealized_pnl
                sl_risk_usd = float(enriched.sl_risk_usd or 0.0)
                r_mult = float(enriched.r_multiple or 0.0)
            if (live_px is None or live_px <= 0) and tick is not None:
                live_px = tick.bid if trade.direction.value == "BUY" else tick.ask
            if (live_px is None or live_px <= 0) and visible_bars:
                live_px = float(visible_bars[-1].close)
            if unrealized_pnl is None and live_px is not None:
                calc_pnl, _, calc_sl_risk, _, _, _ = calculate_trade_metrics(
                    norm,
                    trade.direction,
                    trade.entry_price,
                    live_px,
                    trade.stop_loss,
                    trade.take_profit,
                    trade.lot_size,
                )
                unrealized_pnl = calc_pnl
                sl_risk_usd = calc_sl_risk
                r_mult = round(calc_pnl / calc_sl_risk, 2) if calc_sl_risk > 0 else 0.0
        else:
            ref_px = trade.exit_price if (trade.exit_price and trade.exit_price > 0) else trade.entry_price
            calc_pnl, _, calc_sl_risk, _, _, _ = calculate_trade_metrics(
                norm,
                trade.direction,
                trade.entry_price,
                ref_px,
                trade.stop_loss,
                trade.take_profit,
                trade.lot_size,
            )
            real_pnl = trade.pnl if trade.pnl is not None else calc_pnl
            sl_risk_usd = calc_sl_risk
            r_mult = round(real_pnl / calc_sl_risk, 2) if calc_sl_risk > 0 else 0.0

        strat = ctx.registry.get(sid)
        params = ctx.settings.get_effective_params(sid)
        risk_cfg = ctx.settings.get_effective_risk_config(sid)
        sl_tp_policy = risk_cfg.describe(ap_cfg.tp_r_multiple)

        causal_cutoff = entry_ep - tf_sec
        vis_start = int(visible_bars[0].timestamp.timestamp()) if visible_bars else (entry_ep - tf_sec * bars_before)
        entry_decision = None
        entry_overlays: dict[str, Any] = {}
        if strat is not None and bars_padded:
            htf_bars = await load_htf_bars_for_strategies(
                ctx.router,
                symbol=norm,
                strategies_with_params=[(strat, params)],
                is_live=is_live,
                anchor_start_epoch=entry_ep,
                anchor_end_epoch=entry_ep,
            )
            entry_decision, entry_overlays = await asyncio.to_thread(
                build_strategy_chart_bundle,
                strat,
                symbol=norm,
                timeframe=tf,
                bars=bars_padded,
                live_price=trade.entry_price,
                tp_r_multiple=ap_cfg.tp_r_multiple,
                params=params,
                cutoff_time=causal_cutoff,
                visible_start_time=vis_start,
                htf_bars=htf_bars or None,
            )

        mfe_r, mae_r, hold_bars = compute_bar_mfe_mae(
            bars_padded,
            direction=trade.direction.value,
            entry_price=trade.entry_price,
            stop_loss=trade.stop_loss,
            start_epoch=entry_ep,
            end_epoch=None if is_live else exit_ep,
            live_price=live_px if is_live else None,
        )

        win_start_t = entry_ep - tf_sec * bars_before
        win_end_t = None if is_live else ((exit_ep or entry_ep) + tf_sec * bars_after)
        ohlcv_window = sample_ohlcv_window(
            visible_bars or bars_padded,
            start_epoch=win_start_t,
            end_epoch=win_end_t,
            digits=spec.digits,
        )

        risk_pts = abs(float(trade.entry_price) - float(trade.stop_loss))
        reward_pts = abs(float(trade.take_profit) - float(trade.entry_price))
        planned_rr = round(reward_pts / risk_pts, 2) if risk_pts > 0 else 0.0
        dur_sec = max(0, (now_ep if is_live else (exit_ep or entry_ep)) - entry_ep)
        dur_hours = round(dur_sec / 3600.0, 2)

        anatomy = extract_anatomy_summary(
            entry_decision,
            entry_overlays,
            fallback_reason=linked_sig.reason if linked_sig else None,
            fallback_score=linked_sig.score if linked_sig else None,
            fallback_checklist=list(linked_sig.checklist) if (linked_sig and linked_sig.checklist) else None,
        )

        audit_timeline = ctx.db.get_audit_for_item(trade_id=trade.id, signal_uid=trade.signal_uid)
        pnl_display = round(float(unrealized_pnl if is_live else (trade.pnl or 0.0)), 2)
        exit_reason_code = "OPEN" if is_live else (trade.exit_reason or "CLOSED")
        exit_reason_label = "Açık Pozisyon" if is_live else _EXIT_REASON_LABELS.get(exit_reason_code, exit_reason_code)

        item_uid = f"POS-#{trade.id}" if is_live else f"TRD-#{trade.id}"
        trade_data: dict[str, Any] = {
            "id": trade.id or 0,
            "trade_uid": item_uid,
            "signal_uid": trade.signal_uid,
            "strategy_id": sid,
            "strategy_name": trade.strategy_name or sid,
            "symbol": norm,
            "timeframe": tf,
            "direction": trade.direction.value,
            "entry_time": entry_ep,
            "exit_time": exit_ep or now_ep,
            "entry_time_utc": trade.entry_time.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "exit_time_utc": (
                trade.exit_time.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                if trade.exit_time
                else None
            ),
            "duration_hours": dur_hours,
            "hold_bars": hold_bars,
            "entry_price": round(float(trade.entry_price), spec.digits),
            "exit_price": (
                round(float(live_px), spec.digits)
                if is_live and live_px is not None
                else round(float(trade.exit_price if trade.exit_price is not None else trade.entry_price), spec.digits)
            ),
            "current_price": round(float(live_px), spec.digits) if live_px is not None else None,
            "stop_loss": round(float(trade.stop_loss), spec.digits),
            "take_profit": round(float(trade.take_profit), spec.digits),
            "lot_size": trade.lot_size,
            "pnl": pnl_display,
            "unrealized_pnl": pnl_display if is_live else None,
            "sl_risk_usd": round(sl_risk_usd, 2),
            "r_multiple": r_mult,
            "mfe_r": mfe_r,
            "mae_r": mae_r,
            "planned_rr": planned_rr,
            "risk_pips": round(risk_pts / spec.pip_size, 1) if spec.pip_size > 0 else 0.0,
            "status": trade.status,
            "exit_reason": exit_reason_code,
            "exit_reason_label": exit_reason_label,
            "score": linked_sig.score if linked_sig else anatomy.get("decision_score"),
            "reason": (linked_sig.reason if linked_sig else None) or anatomy.get("decision_reason") or "",
        }

        return build_ai_dossier_payload(
            mode=mode,
            source_type="signals",
            lifecycle_status=trade.status,
            is_live=is_live,
            item_uid=item_uid,
            symbol=norm,
            timeframe=tf,
            strategy_id=sid,
            strategy_name=trade.strategy_name or sid,
            sl_tp_policy=sl_tp_policy,
            strategy_params=params,
            trade_data=trade_data,
            entry_epoch=entry_ep,
            anatomy=anatomy,
            ohlcv_window=ohlcv_window,
            digits=spec.digits,
            audit_timeline=audit_timeline,
            top_level_extra={
                "resolved_kind": "position" if is_live else "trade",
                "trade_id": trade.id or 0,
                "signal_uid": trade.signal_uid,
            },
        )

    # ---------- Durum B: Etkin (ACTIVE) veya Geçmiş (EXPIRED/CANCELLED/EXECUTED) Sinyal ----------
    assert sig is not None
    is_live = sig.status == "ACTIVE"
    mode = "active_signal" if is_live else "historical_signal"
    linked_trade = ctx.db.get_trade_by_ref(sig.signal_uid)

    norm = normalize_symbol(sig.symbol)
    spec = infer_instrument_spec(norm)
    sid = sig.strategy_id
    tf = (sig.timeframe or "15m").lower()
    tf_sec = TF_SECONDS.get(tf, 900)
    created_ep = int(sig.created_at.timestamp())
    closed_ep = int(sig.closed_at.timestamp()) if sig.closed_at else None

    bars_padded, visible_bars, _ = await load_cockpit_window_bars(
        ctx.router,
        symbol=norm,
        timeframe=tf,
        entry_epoch=created_ep,
        exit_epoch=closed_ep or created_ep,
        is_live=is_live,
        bars_before=bars_before,
        bars_after=bars_after,
    )

    live_px = None
    if is_live:
        tick = await ctx.router.get_realtime_tick(norm, max_age_seconds=15.0, allow_fallback_cache=True)
        if tick is not None:
            live_px = tick.mid
        elif visible_bars:
            live_px = float(visible_bars[-1].close)

    strat = ctx.registry.get(sid)
    params = ctx.settings.get_effective_params(sid)
    risk_cfg = ctx.settings.get_effective_risk_config(sid)
    sl_tp_policy = risk_cfg.describe(ap_cfg.tp_r_multiple)

    causal_cutoff = created_ep - tf_sec
    vis_start = int(visible_bars[0].timestamp.timestamp()) if visible_bars else (created_ep - tf_sec * bars_before)
    entry_decision = None
    entry_overlays: dict[str, Any] = {}
    if strat is not None and bars_padded:
        htf_bars = await load_htf_bars_for_strategies(
            ctx.router,
            symbol=norm,
            strategies_with_params=[(strat, params)],
            is_live=is_live,
            anchor_start_epoch=created_ep,
            anchor_end_epoch=created_ep,
        )
        entry_decision, entry_overlays = await asyncio.to_thread(
            build_strategy_chart_bundle,
            strat,
            symbol=norm,
            timeframe=tf,
            bars=bars_padded,
            live_price=sig.entry_price,
            tp_r_multiple=ap_cfg.tp_r_multiple,
            params=params,
            cutoff_time=causal_cutoff,
            visible_start_time=vis_start,
            htf_bars=htf_bars or None,
        )

    # Sinyal sonrası fiyatın ilerleyişi (aktifse bugüne, geçmişse sinyal sonrası pencere boyunca)
    mfe_end_ep = None if is_live else ((closed_ep or created_ep) + tf_sec * bars_after)
    mfe_r, mae_r, hold_bars = compute_bar_mfe_mae(
        bars_padded,
        direction=sig.direction.value,
        entry_price=sig.entry_price,
        stop_loss=sig.stop_loss,
        start_epoch=created_ep,
        end_epoch=mfe_end_ep,
        live_price=live_px if is_live else None,
    )

    win_start_t = created_ep - tf_sec * bars_before
    win_end_t = None if is_live else ((closed_ep or created_ep) + tf_sec * bars_after)
    ohlcv_window = sample_ohlcv_window(
        visible_bars or bars_padded,
        start_epoch=win_start_t,
        end_epoch=win_end_t,
        digits=spec.digits,
    )

    risk_pts = abs(float(sig.entry_price) - float(sig.stop_loss))
    reward_pts = abs(float(sig.take_profit_1) - float(sig.entry_price))
    planned_rr = round(reward_pts / risk_pts, 2) if risk_pts > 0 else 0.0
    dist_pips = (
        round(abs(float(live_px) - float(sig.entry_price)) / spec.pip_size, 1)
        if (live_px is not None and spec.pip_size > 0)
        else None
    )
    dur_sec = max(0, (now_ep if is_live else (closed_ep or created_ep)) - created_ep)
    dur_hours = round(dur_sec / 3600.0, 2)

    anatomy = extract_anatomy_summary(
        entry_decision,
        entry_overlays,
        fallback_reason=sig.reason,
        fallback_score=sig.score,
        fallback_checklist=list(sig.checklist) if sig.checklist else None,
    )

    inv_label = (
        _SIGNAL_REASON_LABELS.get(sig.invalidation_reason, sig.invalidation_reason)
        if sig.invalidation_reason
        else None
    )
    linked_summary: str | None = None
    if linked_trade is not None:
        lt_pnl = linked_trade.pnl
        pnl_part = f" · PnL {'+' if (lt_pnl or 0) >= 0 else ''}${lt_pnl:.2f}" if lt_pnl is not None else ""
        linked_summary = f"#{linked_trade.id} ({linked_trade.status}{pnl_part})"

    audit_timeline = ctx.db.get_audit_for_item(
        trade_id=linked_trade.id if linked_trade else None,
        signal_uid=sig.signal_uid,
    )

    trade_data = {
        "id": sig.id or 0,
        "trade_uid": sig.signal_uid,
        "signal_uid": sig.signal_uid,
        "strategy_id": sid,
        "strategy_name": sig.strategy_name or sid,
        "symbol": norm,
        "timeframe": tf,
        "direction": sig.direction.value,
        "entry_time": created_ep,
        "exit_time": closed_ep or created_ep,
        "entry_time_utc": sig.created_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "exit_time_utc": (
            sig.closed_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if sig.closed_at
            else None
        ),
        "expires_at_utc": (
            sig.expires_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            if sig.expires_at
            else None
        ),
        "duration_hours": dur_hours,
        "hold_bars": hold_bars,
        "entry_price": round(float(sig.entry_price), spec.digits),
        "exit_price": round(float(live_px), spec.digits) if live_px is not None else round(float(sig.entry_price), spec.digits),
        "current_price": round(float(live_px), spec.digits) if live_px is not None else None,
        "distance_to_entry_pips": dist_pips,
        "stop_loss": round(float(sig.stop_loss), spec.digits),
        "take_profit": round(float(sig.take_profit_1), spec.digits),
        "take_profit_2": round(float(sig.take_profit_2), spec.digits) if sig.take_profit_2 else None,
        "lot_size": 0.0,
        "pnl": 0.0,
        "r_multiple": 0.0,
        "mfe_r": mfe_r,
        "mae_r": mae_r,
        "planned_rr": planned_rr,
        "risk_pips": round(risk_pts / spec.pip_size, 1) if spec.pip_size > 0 else 0.0,
        "status": sig.status,
        "score": sig.score,
        "exit_reason": sig.invalidation_reason or sig.status,
        "invalidation_reason": sig.invalidation_reason,
        "invalidation_label": inv_label,
        "linked_trade_id": linked_trade.id if linked_trade else None,
        "linked_trade_summary": linked_summary,
        "reason": sig.reason or anatomy.get("decision_reason") or "",
    }

    return build_ai_dossier_payload(
        mode=mode,
        source_type="signals",
        lifecycle_status=sig.status,
        is_live=is_live,
        item_uid=sig.signal_uid,
        symbol=norm,
        timeframe=tf,
        strategy_id=sid,
        strategy_name=sig.strategy_name or sid,
        sl_tp_policy=sl_tp_policy,
        strategy_params=params,
        trade_data=trade_data,
        entry_epoch=created_ep,
        anatomy=anatomy,
        ohlcv_window=ohlcv_window,
        digits=spec.digits,
        audit_timeline=audit_timeline,
        top_level_extra={
            "resolved_kind": "signal",
            "trade_id": linked_trade.id if linked_trade else 0,
            "signal_uid": sig.signal_uid,
        },
    )
