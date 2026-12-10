"""Faz 10 Testleri: Sinyalci Mumcu Canlı Strateji Paritesi, Takvim/Tatil Kalkanı ve Dinamik Veri Tamamlama."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.backend.common.clock import SimClock
from app.backend.common.instruments import (
    infer_instrument_spec,
    required_countries_for_symbols,
    required_currencies_for_symbols,
)
from app.backend.common.market_calendar import (
    calendar_block,
    holidays_for_currency,
    register_dynamic_holidays,
)
from app.backend.common.types import BacktestRequest, Direction, OHLCVBar, ShieldConfig
from app.backend.engine.backtest import _CausalPrecomputeCache, _make_causal_signal_fn
from app.backend.engine.data_hydrator import SymbolDataHydrator
from app.backend.engine.decision_chain import compute_expires_at
from app.backend.engine.news_calendar import EconomicCalendarService
from app.backend.engine.shields import evaluate_entry_shields
from app.backend.main import create_app
from app.backend.providers.historical_archive import HistoricalArchiveStore, write_histdata_parquet
from app.backend.providers.router import MarketDataRouter
from app.backend.storage.db import DatabaseManager
from app.backend.strategies.base import StrategyContext
from app.backend.strategies.registry import StrategyRegistry
from app.backend.strategies.sinyalci_mumcu_sweep_choch import (
    SinyalciMumcuSweepChochStrategy,
    SinyalciMumcuSweepParams,
    sm_evaluate,
)


def _bar(
    idx: int,
    o: float,
    h: float,
    l: float,
    c: float,
    *,
    symbol: str = "XAUUSD",
    start: datetime | None = None,
) -> OHLCVBar:
    base = start or datetime(2026, 3, 2, 0, 0, tzinfo=timezone.utc)
    return OHLCVBar(
        symbol=symbol,
        timeframe="1h",
        timestamp=base + timedelta(hours=idx),
        open=o,
        high=max(h, o, c),
        low=min(l, o, c),
        close=c,
        volume=1000.0,
    )


def _build_synthetic_bull_sweep_choch_bars(*, include_leg_fvg: bool = True) -> list[OHLCVBar]:
    """
    Sinyalci Mumcu Paket A kurallarına tam uyan sentetik BULL Sweep + CHoCH + Bacak FVG serisi:
    - 0..41: düzenli dalgalanan mumlar (ATR ~ 4.0)
    - idx=30: Swing Low (price=2000.0), confirmed_idx=32
    - idx=36: Opposing Swing High (price=2010.0), confirmed_idx=38 (30 < 36 < 42)
    - idx=42: Sweep bar (low=1998.5 < 2000.0, close=2002.0 > 2000.0, high=2003.0)
    - idx=43: Güçlü yükseliş mumu (open=2002.0, low=2002.0, high=2009.0, close=2008.5)
    - idx=44: CHoCH kırılım mumu (close=2013.0 > 2010.0):
        - include_leg_fvg=True: low=2006.0 > bars[42].high=2003.0 (gap=3.0 >= 0.3 * ATR)
        - include_leg_fvg=False: low=2002.5 <= bars[42].high=2003.0 (FVG yok)
    """
    bars: list[OHLCVBar] = []
    for i in range(42):
        # Nazik sinüs dalgası, ATR ~ 3.5-4.0
        mid = 2006.0 + 1.5 * math.sin(i * 0.4)
        o = mid - 0.5
        c = mid + 0.5
        h = mid + 1.8
        l = mid - 1.8
        bars.append(_bar(i, o, h, l, c))

    # Swing Low at idx=30 (k=2 -> 28,29,31,32 daha yüksek low'a sahip)
    bars[28] = _bar(28, 2004.0, 2006.0, 2003.0, 2005.0)
    bars[29] = _bar(29, 2003.5, 2005.0, 2002.0, 2002.5)
    bars[30] = _bar(30, 2002.0, 2003.5, 2000.0, 2001.5)
    bars[31] = _bar(31, 2002.0, 2004.5, 2001.5, 2004.0)
    bars[32] = _bar(32, 2004.0, 2006.0, 2003.0, 2005.5)
    bars[33] = _bar(33, 2005.5, 2007.5, 2004.5, 2006.5)

    # Opposing Swing High at idx=36 (k=2 -> 34,35,37,38 daha düşük high'a sahip; kırılmamış)
    bars[34] = _bar(34, 2006.5, 2008.0, 2005.5, 2007.5)
    bars[35] = _bar(35, 2007.5, 2009.0, 2006.5, 2008.5)
    bars[36] = _bar(36, 2008.5, 2010.0, 2007.0, 2008.0)
    bars[37] = _bar(37, 2007.5, 2008.5, 2005.5, 2006.0)
    bars[38] = _bar(38, 2006.0, 2007.5, 2004.5, 2005.0)
    bars[39] = _bar(39, 2005.0, 2006.5, 2003.5, 2004.0)
    bars[40] = _bar(40, 2004.0, 2005.5, 2002.5, 2003.0)
    bars[41] = _bar(41, 2003.0, 2004.5, 2001.5, 2002.0)

    # idx=42: Sweep bar (SSL 2000.0 altına fitil, üstünde kapanış)
    bars.append(_bar(42, 2002.0, 2003.0, 1998.5, 2002.2))
    # idx=43: Güçlü itki mumu
    bars.append(_bar(43, 2002.2, 2009.0, 2002.0, 2008.5))
    # idx=44: CHoCH kapanışı (2013.0 > 2010.0)
    if include_leg_fvg:
        bars.append(_bar(44, 2008.5, 2014.0, 2006.0, 2013.0))
    else:
        bars.append(_bar(44, 2008.5, 2014.0, 2002.5, 2013.0))

    return bars


def _make_wave_series(n: int = 360) -> list[OHLCVBar]:
    """Çoklu sweep/CHoCH kurulumu üreten deterministik H1 bar dizisi."""
    bars: list[OHLCVBar] = []
    price = 2000.0
    for i in range(n):
        wave = math.sin(i * 0.27) * 6.0 + math.cos(i * 0.11) * 4.0
        jump = 0.0
        # Periyodik keskin sweep + dönüş itkileri enjekte et
        mod = i % 35
        if mod == 20:
            jump = -4.5
        elif mod == 21:
            jump = 7.5
        elif mod == 22:
            jump = 6.0
        elif mod == 32:
            jump = 4.5
        elif mod == 33:
            jump = -7.5
        elif mod == 34:
            jump = -6.0

        o = price
        c = price + (wave * 0.15) + jump
        wick_up = 2.8 if mod in (32,) else 1.2
        wick_dn = 2.8 if mod in (20,) else 1.2
        h = max(o, c) + wick_up
        l = min(o, c) - wick_dn
        bars.append(_bar(i, o, h, l, c))
        price = c
    return bars


# ---------- 1. Registry & Paket A Regresyon Testleri ----------


def test_registry_discovers_sinyalci_mumcu_separately():
    reg = StrategyRegistry()
    ids = reg.ids()
    assert "sinyalci_mumcu_sweep_choch" in ids
    assert "sweep_choch_reversal" in ids

    strat = reg.get("sinyalci_mumcu_sweep_choch")
    assert strat is not None
    meta = strat.metadata()
    assert meta["recommended_timeframe"] == "1h"
    assert meta["defaults"]["swing_k"] == 2
    assert meta["defaults"]["sweep_lookback_bars"] == 36
    assert meta["defaults"]["choch_window_bars"] == 8
    assert meta["defaults"]["max_setup_age_bars"] == 12
    assert meta["defaults"]["fvg_min_gap_atr"] == 0.3
    assert meta["defaults"]["sl_buffer_atr"] == 0.25
    assert meta["defaults"]["r_min_atr"] == 1.0
    assert meta["defaults"]["r_max_atr"] == 4.5
    assert meta["defaults"]["entry_mode"] == "confirm"


def test_paket_a_mandatory_leg_fvg_and_scoring():
    strat = SinyalciMumcuSweepChochStrategy()

    # FVG var -> READY (85 puan = 40 + 20 + 25)
    bars_ok = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=True)
    dec_ok = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="1h",
            bars=bars_ok,
            live_price=bars_ok[-1].close,
        )
    )
    assert dec_ok.setup == Direction.BUY
    assert dec_ok.stage_code == "READY"
    assert dec_ok.score == 85
    assert dec_ok.score_breakdown == {"sweep_choch": 40, "confirm": 20, "r_band": 25}
    assert dec_ok.stop_loss is not None and dec_ok.stop_loss < 1998.5
    assert dec_ok.zone_bottom == pytest.approx(2003.0)
    assert dec_ok.zone_top == pytest.approx(2006.0)

    # FVG yok -> NO_ZONE (0 puan) — Paket A zorunlu bacak FVG kuralı!
    bars_no_fvg = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=False)
    dec_no = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="1h",
            bars=bars_no_fvg,
            live_price=bars_no_fvg[-1].close,
        )
    )
    assert dec_no.setup == Direction.NONE
    assert dec_no.stage_code == "NO_ZONE"
    assert dec_no.score == 0

    # 1 bar sonra confirm modu WAIT_ZONE (40 puan) olmalı
    bars_next = list(bars_ok) + [_bar(45, 2013.0, 2014.0, 2011.5, 2012.5)]
    dec_wait = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="1h",
            bars=bars_next,
            live_price=2012.5,
        )
    )
    assert dec_wait.setup == Direction.NONE
    assert dec_wait.stage_code == "WAIT_ZONE"
    assert dec_wait.score == 40

    # Retest modu: ilk temasta (önceki kapalı bar dokunmamışsa) canlı fiyat FVG içindeyse READY
    dec_retest_ok = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="1h",
            bars=bars_next,
            live_price=2004.5,
            params={"entry_mode": "retest"},
        )
    )
    assert dec_retest_ok.setup == Direction.BUY
    assert dec_retest_ok.score == 85

    # Retest modu: daha önce bir kapalı bar FVG'ye dokunduysa (touched) artık WAIT_ZONE
    bars_touched = list(bars_ok) + [
        _bar(45, 2012.0, 2012.5, 2005.0, 2011.0),
        _bar(46, 2011.0, 2011.5, 2007.0, 2008.0),
    ]
    dec_retest_used = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="1h",
            bars=bars_touched,
            live_price=2004.5,
            params={"entry_mode": "retest"},
        )
    )
    assert dec_retest_used.setup == Direction.NONE
    assert dec_retest_used.stage_code == "WAIT_ZONE"


def test_zero_lookahead_prefix_invariance():
    strat = SinyalciMumcuSweepChochStrategy()
    bars = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=True)
    d1 = strat.evaluate(StrategyContext(symbol="XAUUSD", timeframe="1h", bars=bars, live_price=bars[-1].close))

    # Geleceğe ekstrem mumlar ekleyip tekrar [:len(bars)] ile kıyasla
    mutated = list(bars) + [_bar(45, 2013.0, 2200.0, 1800.0, 1850.0)]
    d2 = strat.evaluate(
        StrategyContext(symbol="XAUUSD", timeframe="1h", bars=mutated[: len(bars)], live_price=bars[-1].close)
    )
    assert d1.setup == d2.setup
    assert d1.score == d2.score
    assert d1.stop_loss == d2.stop_loss
    assert d1.zone_key == d2.zone_key


def test_o_n_backtest_parity_matches_evaluate_zero_drift():
    """Backtest O(N) hızlı yolu, her bar i için sm_evaluate(bars[:i+1], close[i]) ile 0 sapma üretmelidir."""
    strat = SinyalciMumcuSweepChochStrategy()
    # Hem BULL hem BEAR Paket A kurulumu içeren deterministik seri (45 bar + 55 bar devam/dönüş)
    bull_bars = _build_synthetic_bull_sweep_choch_bars(include_leg_fvg=True)
    # Devamına simetrik BEAR Sweep+CHoCH+FVG kurulumu ekle (45..99)
    bars = list(bull_bars)
    for k in range(45, 95):
        mid = 2015.0 + 1.4 * math.sin(k * 0.4)
        bars.append(_bar(k, mid - 0.5, mid + 1.7, mid - 1.7, mid + 0.5))

    # Swing High at idx=80 (price=2025.0), confirmed=82
    bars[78] = _bar(78, 2018.0, 2020.0, 2017.0, 2019.0)
    bars[79] = _bar(79, 2019.0, 2022.0, 2018.5, 2021.0)
    bars[80] = _bar(80, 2021.0, 2025.0, 2020.0, 2022.0)
    bars[81] = _bar(81, 2022.0, 2023.0, 2019.0, 2020.0)
    bars[82] = _bar(82, 2020.0, 2021.0, 2018.0, 2019.0)
    bars[83] = _bar(83, 2019.0, 2020.0, 2017.0, 2018.0)

    # Opposing Swing Low at idx=86 (price=2015.0), confirmed=88 (80 < 86 < 92)
    bars[84] = _bar(84, 2018.0, 2019.0, 2016.5, 2017.0)
    bars[85] = _bar(85, 2017.0, 2018.0, 2016.0, 2016.5)
    bars[86] = _bar(86, 2016.5, 2018.0, 2015.0, 2017.5)
    bars[87] = _bar(87, 2017.5, 2019.5, 2016.5, 2019.0)
    bars[88] = _bar(88, 2019.0, 2021.0, 2018.0, 2020.5)
    bars[89] = _bar(89, 2020.5, 2022.0, 2019.5, 2021.5)
    bars[90] = _bar(90, 2021.5, 2023.0, 2020.5, 2022.5)
    bars[91] = _bar(91, 2022.5, 2024.0, 2021.5, 2023.5)

    # idx=92: BEAR Sweep (2025.0 üstüne fitil, altında kapanış)
    bars[92] = _bar(92, 2023.5, 2026.5, 2022.5, 2023.0)
    # idx=93: Güçlü düşüş mumu
    bars[93] = _bar(93, 2023.0, 2023.2, 2016.0, 2016.5)
    # idx=94: BEAR CHoCH (close=2012.0 < 2015.0) + Bacak FVG (high=2019.0 < bars[92].low=2022.5)
    bars[94] = _bar(94, 2016.5, 2019.0, 2011.0, 2012.0)

    params = SinyalciMumcuSweepParams().model_dump()
    req = BacktestRequest(symbol="XAUUSD", timeframe="1h", strategy_ids=[strat.id])
    cache = _CausalPrecomputeCache(bars)
    eval_fn, _ = _make_causal_signal_fn(strat, bars, req, params, cache)

    p = SinyalciMumcuSweepParams()
    seen_dirs: set[Direction] = set()
    for i in range(len(bars)):
        fast = eval_fn(i)
        ref = sm_evaluate(bars[: i + 1], bars[i].close, p)
        if ref.code is None and ref.direction in (Direction.BUY, Direction.SELL):
            assert fast is not None, f"Bar {i}: referans sinyal üretti ama O(N) yolu None döndü"
            assert fast[0] == ref.direction
            assert fast[1] == pytest.approx(ref.sl, rel=1e-9, abs=1e-9)
            seen_dirs.add(fast[0])
        else:
            assert fast is None, f"Bar {i}: referans {ref.code} iken O(N) yolu sinyal üretti: {fast}"

    assert seen_dirs == {Direction.BUY, Direction.SELL}


# ---------- 2. Takvim, Tatil, Pazar Açılışı ve H1 TTL Tavanı ----------


def test_market_calendar_holidays_weekly_open_and_dynamic_cache(tmp_path: Path, monkeypatch):
    cache_file = tmp_path / "market_holidays_cache.json"
    monkeypatch.setenv("SMC_HOLIDAYS_CACHE", str(cache_file))

    # 1. US Bağımsızlık Günü (2026-07-04 Cumartesi -> Cuma 2026-07-03 gözlenen tatil)
    res_us = calendar_block("XAUUSD", datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc))
    assert res_us is not None and res_us[0] == "HOLIDAY"

    # 2. Yeni eklenen majör parite (AUDUSD -> Avustralya Günü 2026-01-26 Pazartesi)
    res_au = calendar_block("AUDUSD", datetime(2026, 1, 26, 10, 0, tzinfo=timezone.utc))
    assert res_au is not None and res_au[0] == "HOLIDAY"

    # 3. Pazar 17:00-19:00 NY haftalık açılış (Yaz saati EDT = UTC-4 -> 21:30 UTC = 17:30 NY)
    res_wo = calendar_block("EURUSD", datetime(2026, 6, 14, 21, 30, tzinfo=timezone.utc))
    assert res_wo is not None and res_wo[0] == "WEEKLY_OPEN"
    # Pazar 19:15 NY (23:15 UTC) -> açık
    assert calendar_block("EURUSD", datetime(2026, 6, 14, 23, 15, tzinfo=timezone.utc)) is None

    # 4. Dinamik tatil kaydı: statik listede olmayan TRY için tatil eklenince USDTRY engellenmeli
    added = register_dynamic_holidays(
        [{"currency": "TRY", "date": "2026-10-29", "title": "Cumhuriyet Bayramı"}]
    )
    assert added == 1
    assert cache_file.exists()
    res_try = calendar_block("USDTRY", datetime(2026, 10, 29, 10, 0, tzinfo=timezone.utc))
    assert res_try is not None and res_try[0] == "HOLIDAY"
    assert "TRY" in res_try[1]
    assert date_key_in_holidays("TRY", 2026, "2026-10-29")

    # ShieldConfig üzerinden block_holidays=False / block_weekly_open=False kapatılabilir
    cfg_off = ShieldConfig(block_holidays=False, block_weekly_open=False, news_guard_enabled=False)
    assert evaluate_entry_shields(
        "XAUUSD", datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc), cfg_off, {}, {}
    ) is None


def date_key_in_holidays(ccy: str, year: int, iso_day: str) -> bool:
    from datetime import date

    return date.fromisoformat(iso_day) in holidays_for_currency(ccy, year)


def test_signal_ttl_h1_close_cap():
    # USDJPY TTL = 90 dk. 10:50 UTC'de üretilen sinyal H1 tavanıyla 12:00 UTC'de kesilmeli (12:20 yerine)
    created = datetime(2026, 6, 15, 10, 50, tzinfo=timezone.utc)
    capped = compute_expires_at(created, "USDJPY", cap_at_next_h1_close=True)
    uncapped = compute_expires_at(created, "USDJPY", cap_at_next_h1_close=False)
    assert capped == datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    assert uncapped == datetime(2026, 6, 15, 12, 20, tzinfo=timezone.utc)


# ---------- 3. Dinamik Yeni Parite & Eksik Veri Tamamlama (SymbolDataHydrator) ----------


def test_required_currencies_and_countries_for_new_pairs():
    spec_nzd = infer_instrument_spec("NZDUSD")
    assert spec_nzd.currencies == ["NZD", "USD"]
    spec_de40 = infer_instrument_spec("DE40")
    assert spec_de40.currencies == ["EUR"]
    assert set(required_currencies_for_symbols(["AUDUSD", "USDCHF", "NZDUSD"])) == {"AUD", "USD", "CHF", "NZD"}
    countries = required_countries_for_symbols(["AUDUSD", "USDCHF", "NZDUSD"])
    assert {"AU", "US", "CH", "NZ"}.issubset(set(countries))


@pytest.mark.asyncio
async def test_hydrator_detects_and_fills_missing_data_idempotently(tmp_path: Path, monkeypatch):
    clock = SimClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    db = DatabaseManager(db_path=tmp_path / "test.db", clock=clock)
    archive_dir = tmp_path / "historical"
    cal_parquet = tmp_path / "economic_calendar_4y.parquet"
    hol_cache = tmp_path / "market_holidays_cache.json"
    monkeypatch.setenv("SMC_HOLIDAYS_CACHE", str(hol_cache))

    archive = HistoricalArchiveStore(root_dir=archive_dir)
    news = EconomicCalendarService(parquet_path=cal_parquet)
    router = MarketDataRouter(archive=archive)
    hydrator = SymbolDataHydrator(router=router, news_guard=news, db=db, clock=clock)

    # Başlangıçta AUDUSD için ne arşiv ne haber var -> needs_hydration True
    before = hydrator.inspect_symbol("AUDUSD", years=1)
    assert before["needs_hydration"] is True
    assert before["archive"]["needs_sync"] is True
    assert set(before["news"]["missing_currencies"]) == {"AUD", "USD"}

    # Ağ çağrılarını sahte (deterministik) sağlayıcılarla değiştir
    archive_calls: list[str] = []
    calendar_calls: list[list[str]] = []

    async def fake_ensure_subscribed(symbols: list[str]) -> None:
        return None

    async def fake_sync_for_currencies(currencies: list[str], *, years: int = 4, live_only: bool = False):
        calendar_calls.append(list(currencies))
        now = clock.now()
        rows = [
            {
                "id": f"ev_{c}",
                "title": f"{c} CPI",
                "country": "AU" if c == "AUD" else "US",
                "currency": c,
                "date": (now - timedelta(days=1)).isoformat(),
            }
            for c in currencies
        ]
        news._save_parquet(rows)
        register_dynamic_holidays([{"currency": "AUD", "date": "2026-06-08", "title": "King's Birthday Holiday"}])
        return news.status()

    async def fake_sync_missing(symbol: str, *, years: int = 4, stale_days: int = 3, now_utc=None):
        archive_calls.append(symbol)
        sym_dir = archive._sym_dir(symbol)
        sym_dir.mkdir(parents=True, exist_ok=True)
        now = now_utc or clock.now()
        # 1 yıl önceki yıllık dosya + bu yılın 1..6. ay dosyalarını üret
        sample_ts = pd.date_range(now - timedelta(days=380), now - timedelta(hours=2), periods=40, tz="UTC")
        df = pd.DataFrame(
            {
                "timestamp": sample_ts,
                "open": [0.65] * len(sample_ts),
                "high": [0.66] * len(sample_ts),
                "low": [0.64] * len(sample_ts),
                "close": [0.655] * len(sample_ts),
                "volume": [100.0] * len(sample_ts),
            }
        )
        write_histdata_parquet(df.iloc[:10], sym_dir / f"m1_{now.year - 1}.parquet")
        for m in range(1, now.month + 1):
            write_histdata_parquet(df.iloc[10:], sym_dir / f"m1_{now.year}_{m:02d}.parquet")
        return archive.get_status(symbol)

    monkeypatch.setattr(router, "ensure_subscribed", fake_ensure_subscribed)
    monkeypatch.setattr(news, "sync_for_currencies", fake_sync_for_currencies)
    monkeypatch.setattr(archive, "sync_missing", fake_sync_missing)

    # İlk çalıştırma: hem takvim hem arşiv tamamlanmalı
    res1 = await hydrator.hydrate_symbol("AUDUSD", years=1)
    assert res1["status"] == "done"
    assert res1["after_needs_hydration"] is False
    assert archive_calls == ["AUDUSD"]
    assert len(calendar_calls) == 1 and set(calendar_calls[0]) == {"AUD", "USD"}

    # İkinci çalıştırma: idempotent! Hiçbir ağ/indirme tekrar çağrılmamalı
    res2 = await hydrator.hydrate_symbol("AUDUSD", years=1)
    assert res2["status"] == "done"
    assert "archive_up_to_date" in res2["actions"]
    assert "calendar_up_to_date" in res2["actions"]
    assert len(archive_calls) == 1
    assert len(calendar_calls) == 1


def test_api_watchlist_add_and_data_health_endpoints(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SMC_HISTORICAL_DIR", str(tmp_path / "historical"))
    monkeypatch.setenv("SMC_CALENDAR_PARQUET", str(tmp_path / "cal.parquet"))
    monkeypatch.setenv("SMC_HOLIDAYS_CACHE", str(tmp_path / "holidays.json"))

    clock = SimClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    db = DatabaseManager(db_path=tmp_path / "api.db", clock=clock)
    app = create_app(db=db, clock=clock, enable_background=False)

    with TestClient(app) as client:
        # Yeni parite eklendiğinde data_health raporu anında dönmeli
        r_add = client.post("/api/v1/watchlist/add", json={"symbol": "NZDUSD"})
        assert r_add.status_code == 200
        body = r_add.json()
        assert body["added"] == "NZDUSD"
        assert body["data_health"]["symbol"] == "NZDUSD"
        assert body["data_health"]["needs_hydration"] is True
        assert "NZD" in body["data_health"]["news"]["missing_currencies"]

        # GET /api/v1/data/health uç noktası
        r_health = client.get("/api/v1/data/health", params={"symbol": "NZDUSD"})
        assert r_health.status_code == 200
        h = r_health.json()
        assert h["symbols_count"] == 1
        assert h["missing_symbols"] == ["NZDUSD"]
