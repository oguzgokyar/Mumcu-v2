"""Recep HTF/ MSB Stratejisi birim ve entegrasyon testleri."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.backend.common.types import BacktestRequest, Direction, OHLCVBar
from app.backend.engine.backtest.signals import _CausalPrecomputeCache, _make_causal_signal_fn
from app.backend.engine.backtest.simulator import _simulate_single_strategy
from app.backend.engine.chart_overlays import filter_closed_htf_bars
from app.backend.strategies.base import StrategyContext
from app.backend.strategies.recep_htf_msb import (
    ExtSwing,
    RecepHtfMsbParams,
    RecepHtfMsbStrategy,
    detect_external_swings_4bar,
    detect_valid_htf_sweeps,
)
from app.backend.strategies.registry import StrategyRegistry


def _bar(
    idx: int,
    o: float,
    h: float,
    l: float,
    c: float,
    *,
    tf: str = "1h",
    step_sec: int = 3600,
    start: datetime | None = None,
    symbol: str = "XAUUSD",
) -> OHLCVBar:
    base = start or datetime(2026, 4, 6, 0, 0, tzinfo=timezone.utc)
    return OHLCVBar(
        symbol=symbol,
        timeframe=tf,
        timestamp=base + timedelta(seconds=idx * step_sec),
        open=o,
        high=max(h, o, c),
        low=min(l, o, c),
        close=c,
        volume=100.0,
    )


def _build_htf_series_with_internal_and_sweep(
    *,
    invalidate_after: bool = False,
) -> list[OHLCVBar]:
    """
    1H seri:
    - 0..7: İlk dış tepe SH0 (idx=2, high=2020.0) ve ilk dış dip SL0 (idx=5, low=2000.0).
    - 8..15: Ana [2000, 2020] aralığı İÇİNDE kalan 4-mumluk iç tepe (idx=10, high=2015.0) ve
      iç dip (idx=13, low=2005.0) -> KESİNLİKLE dış swing sayılmamalı!
    - 16: İç tepe 2015.0 üstüne iğne (high=2017.0, close=2012.0) -> iç yapı olduğu için SWP OLMAMALI!
    - 17..22: Yeni dış tepe SH1: idx=18 gövde kırılımı (close=2022.0 > 2020.0),
      idx=19 zirve fitili (high=2030.0, close=2026.0), 20..22 zirveyi aşmaz ->
      4 mum kuralıyla (19, 20, 21, 22) idx=22'de SH1=2030.0 (fitil ucu) ve bunu yaptıran
      son dip SL1 (idx=16 veya öncesi min low) tescillenmeli!
    - 23: Geçerli BSL Sweep mumu: high=2034.0 > 2030.0, close=2027.0 < 2030.0!
    - 24 (opsiyonel invalidate_after=True): high=2036.0 > 2034.0 -> sweep geçersizleşmeli!
    """
    specs = [
        # 0..7: İlk SH0=2020 (idx=2) ve SL0=2000 (idx=5)
        (2010.0, 2014.0, 2008.0, 2012.0),  # 0
        (2012.0, 2017.0, 2011.0, 2016.0),  # 1
        (2016.0, 2020.0, 2014.0, 2015.0),  # 2 -> SH0=2020.0 (fitil)
        (2015.0, 2018.0, 2010.0, 2011.0),  # 3
        (2011.0, 2012.0, 2004.0, 2005.0),  # 4
        (2005.0, 2007.0, 2000.0, 2003.0),  # 5 -> SL0=2000.0 (fitil)
        (2003.0, 2008.0, 2002.0, 2007.0),  # 6
        (2007.0, 2011.0, 2005.0, 2009.0),  # 7
        (2009.0, 2012.0, 2006.0, 2010.0),  # 8 (boot sonrası)
        # 9..15: İç yapı (4 mumlu ama [2000, 2020] aralığı içinde!)
        (2010.0, 2013.0, 2008.0, 2012.0),  # 9
        (2012.0, 2015.0, 2010.0, 2011.0),  # 10 (iç tepe 2015)
        (2011.0, 2014.0, 2009.0, 2010.0),  # 11
        (2010.0, 2013.0, 2007.0, 2008.0),  # 12
        (2008.0, 2010.0, 2005.0, 2009.0),  # 13 (iç dip 2005)
        (2009.0, 2012.0, 2006.0, 2011.0),  # 14
        (2011.0, 2014.0, 2007.0, 2012.0),  # 15
        # 16: İç tepe 2015 üzerine fitil atar ama dış aralık içinde -> sweep değil!
        (2012.0, 2017.0, 2009.5, 2012.5),  # 16 -> aynı zamanda yeni yükselişin dibi (9.5)
        # 17..22: Dış tepe kırılımı (gövde > 2020) + 4 mum kuralı
        (2012.5, 2019.0, 2012.0, 2018.5),  # 17
        (2018.5, 2023.0, 2018.0, 2022.0),  # 18 -> gövde kırılımı (>2020)
        (2022.0, 2030.0, 2021.0, 2026.0),  # 19 -> 1. mum (zirve fitili 2030.0)
        (2026.0, 2028.0, 2022.0, 2024.0),  # 20 -> 2. mum
        (2024.0, 2027.0, 2021.0, 2023.0),  # 21 -> 3. mum
        (2023.0, 2026.0, 2021.0, 2024.0),  # 22 -> 4. mum: SH1=2030.0 onaylanır!
        # 23: Geçerli BSL Sweep (fitil 2034 > 2030, kapanış 2027 < 2030)
        (2024.0, 2034.0, 2023.0, 2027.0),  # 23
    ]
    if invalidate_after:
        # 24: 2034 ötesine mum geldi (2036 > 2034) -> sweep geçersiz!
        specs.append((2027.0, 2036.0, 2026.0, 2028.0))
    return [_bar(i, o, h, l, c, tf="1h", step_sec=3600) for i, (o, h, l, c) in enumerate(specs)]


def test_external_swings_reject_internal_structure_and_use_4bar_wick_rule():
    bars = _build_htf_series_with_internal_and_sweep(invalidate_after=False)

    # 1. 4 mum kuralı sıfır look-ahead: 21. mumda (3. mum) SH1=2030 henüz onaylanmamalı!
    sw_before = detect_external_swings_4bar(bars[:22], confirm_bars=4)
    assert all(s.price != 2030.0 for s in sw_before)

    # 22. mum (4. mum) kapanınca SH1=2030.0 onaylanmalı
    sw_after = detect_external_swings_4bar(bars[:23], confirm_bars=4)
    assert any(s.kind == "H" and s.price == 2030.0 and s.confirmed_idx == 22 for s in sw_after)

    # 2. İç yapı elemesi: 2015.0 (idx=10) ve 2005.0 (idx=13) dış swing listesine GİRMEMELİ
    assert all(s.price != 2015.0 for s in sw_after)
    assert all(s.price != 2005.0 for s in sw_after)

    # 3. İç yapı üzerindeki 2017.0 hareketi sweep üretmemeli; yalnız 2030.0 üzerindeki bar 23 sweep olmalı
    sweeps = detect_valid_htf_sweeps(bars, sw_after, "1h", max_lookback=72)
    assert len(sweeps) == 1
    assert sweeps[0].sweep_idx == 23
    assert sweeps[0].swept_level == 2030.0
    assert sweeps[0].sweep_extreme == 2034.0
    assert sweeps[0].invalidated_at_idx is None


def test_sweep_invalidated_when_subsequent_candle_exceeds_extreme():
    bars = _build_htf_series_with_internal_and_sweep(invalidate_after=True)
    sw = detect_external_swings_4bar(bars, confirm_bars=4)

    # 1. Tek mumlu modda (max_cluster_bars=1): 24. mum 2034 ötesine geçtiği için 23. mum sweep iptal olur
    sweeps_single = detect_valid_htf_sweeps(bars, sw, "1h", max_lookback=72, max_cluster_bars=1)
    assert len(sweeps_single) == 1
    assert sweeps_single[0].invalidated_at_idx == 24

    # 2. 2 mumlu küme modunda (varsayılan max_cluster_bars=2):
    #    - 24. mum 2030 altında kapandığı için 23. mum yine iptal olur, 24. mum (2036) yeni asıl sweep olur
    sweeps_cluster = detect_valid_htf_sweeps(bars, sw, "1h", max_lookback=72, max_cluster_bars=2)
    assert len(sweeps_cluster) == 2
    assert sweeps_cluster[0].sweep_idx == 23 and sweeps_cluster[0].invalidated_at_idx == 24
    assert sweeps_cluster[1].sweep_idx == 24 and sweeps_cluster[1].sweep_extreme == 2036.0
    assert sweeps_cluster[1].cluster_len == 2 and sweeps_cluster[1].invalidated_at_idx is None

    # 3. 24. mum 2030 üstünde gövde kapanışı yaparsa 2. mum da sweep sayılmaz!
    bars_body_break = list(bars[:-1]) + [_bar(24, 2027.0, 2036.0, 2026.0, 2032.0, tf="1h", step_sec=3600)]
    sweeps_body = detect_valid_htf_sweeps(bars_body_break, sw, "1h", max_lookback=72, max_cluster_bars=2)
    assert len(sweeps_body) == 1
    assert sweeps_body[0].invalidated_at_idx == 24


def test_causal_htf_filter_excludes_unclosed_1h_bar():
    base = datetime(2026, 4, 6, 9, 0, tzinfo=timezone.utc)
    # 1H mumlar: 09:00 (kapanış 10:00) ve 10:00 (kapanış 11:00)
    htf_1h = [
        _bar(0, 2000, 2010, 1995, 2005, tf="1h", step_sec=3600, start=base),
        _bar(1, 2005, 2020, 2000, 2015, tf="1h", step_sec=3600, start=base),
    ]
    # 5M mumlar: 10:50 mumu (kapanış 10:55) -> 10:00 1H mumu henüz kapanmadı!
    ltf_5m = [
        _bar(0, 2005, 2008, 2003, 2006, tf="5m", step_sec=300, start=datetime(2026, 4, 6, 10, 50, tzinfo=timezone.utc)),
    ]
    filtered = filter_closed_htf_bars({"1h": htf_1h}, ltf_timeframe="5m", eval_bars=ltf_5m)
    assert len(filtered["1h"]) == 1
    assert filtered["1h"][0].timestamp == base

    # 10:55 5M mumu (kapanış 11:00) -> 10:00 1H mumu tam 11:00'de kapanır ve dahil olur!
    ltf_5m.append(
        _bar(0, 2006, 2016, 2005, 2015, tf="5m", step_sec=300, start=datetime(2026, 4, 6, 10, 55, tzinfo=timezone.utc))
    )
    filtered2 = filter_closed_htf_bars({"1h": htf_1h}, ltf_timeframe="5m", eval_bars=ltf_5m)
    assert len(filtered2["1h"]) == 2


def _build_mtf_5m_and_htf_for_msb_test(*, include_near_blocking_liq: bool = False):
    """
    1H: bar 23 (10:00-11:00 UTC) saat 11:00'de 2030.0 SH1'i 2034.0 fitiliyle süpürüp 2027.0'da kapanır.
    5M: 1H verisiyle hizalı 5M mumları:
      - 10:15..10:25 arası dalga başlangıç Swing Low (2022.0, k=2)
      - 10:35..10:55 arası 2034.0 zirvesine yükselip 2027.0'da kapanır (1H bar 23 kapanışı)
      - 11:00 5M mumu: 2027 -> 2023.5 (henüz > 2022.0 -> WAIT_ZONE)
      - 11:05 5M mumu: 2023.5 -> 2020.0 (< 2022.0 -> 5M MSB onaylı doğrudan SELL!)
    """
    base_1h = datetime(2026, 4, 6, 0, 0, tzinfo=timezone.utc)
    # _build_htf_series_with_internal_and_sweep içinde bar 23 = 23:00 olur; daha temiz hiza için base kullanalım:
    htf_1h = _build_htf_series_with_internal_and_sweep(invalidate_after=False)
    if include_near_blocking_liq:
        # Mevcut SSL1=2000 uzak (~1.4R) olsun; 2012.0 civarında yakın bir dış SSL simüle etmek için
        # bar 16'daki low'u değiştirelim veya SL/TP hesabında 2012.0 yakın dış SL oluşturalım:
        # Alternatif: min_target_rr=1.8 iken SL=2034+buf (~2034.3), Entry=2020, Risk=14.3 -> 1.8R = 25.7 puan -> 1994.3.
        # Mevcut en yakın dış SL1 (~2009.5 veya 2000.0): Entry=2020'den 2000.0'a mesafe 20.0 / 14.3 = 1.40R (< 1.8R)!
        # Yani bar 5'teki SL0=2000.0 zaten < 1.8R mesafede engelleyici dış likidite oluşturuyor!
        pass

    # 1H bar 23 zamanı: base_1h + 23h = 2026-04-06 23:00 (kapanış 2026-04-07 00:00)
    swp_open = htf_1h[23].timestamp
    swp_close = swp_open + timedelta(hours=1)
    # 60 adet 5M mumu üret: [swp_open - 4h .. swp_close + 10m]
    bars_5m: list[OHLCVBar] = []
    start_5m = swp_open - timedelta(hours=4)
    # 48 adet ısınma 5M mumu (start_5m .. swp_open)
    for i in range(48):
        mid = 2024.0 + (0.6 if i % 2 == 0 else -0.6)
        bars_5m.append(
            _bar(i, mid - 0.3, mid + 0.8, mid - 0.8, mid + 0.2, tf="5m", step_sec=300, start=start_5m)
        )

    # 12 adet 5M mumu (swp_open .. swp_close):
    # idx 48..50: düşüş ve dip oluşturma
    # idx 51: Swing Low (low=2022.0) — 49,50 > 2022.0, 52,53 > 2022.0 (k=2)
    # idx 54..57: yükseliş dalgası, idx 56 high=2034.0 (sweep extreme!)
    # idx 58..59: 2027.0'a geri dönüş (1H kapanışı)
    in_hour_specs = [
        (2024.0, 2025.0, 2023.2, 2023.8),  # 48
        (2023.8, 2024.5, 2023.0, 2023.2),  # 49
        (2023.2, 2023.8, 2022.5, 2022.8),  # 50
        (2022.8, 2023.6, 2022.0, 2023.4),  # 51 -> 5M Swing Low = 2022.0 (confirmed at 53)
        (2023.4, 2025.0, 2022.6, 2024.8),  # 52
        (2024.8, 2027.0, 2024.0, 2026.5),  # 53
        (2026.5, 2029.5, 2026.0, 2029.0),  # 54
        (2029.0, 2032.5, 2028.5, 2031.5),  # 55
        (2031.5, 2034.0, 2030.5, 2031.0),  # 56 -> Sweep zirvesi 2034.0
        (2031.0, 2031.5, 2028.5, 2029.0),  # 57
        (2029.0, 2029.5, 2027.0, 2027.5),  # 58
        (2027.5, 2028.0, 2026.5, 2027.0),  # 59 -> 1H bar 23 tam burada kapanır!
    ]
    for off, (o, h, l, c) in enumerate(in_hour_specs):
        bars_5m.append(_bar(48 + off, o, h, l, c, tf="5m", step_sec=300, start=start_5m))

    # Post-sweep 5M mumları:
    # 60: henüz kırmadı -> WAIT_ZONE
    bars_5m.append(_bar(60, 2027.0, 2027.8, 2023.5, 2024.0, tf="5m", step_sec=300, start=start_5m))
    # 61: 2022.0 altında kapanış (close=2020.0 < 2022.0) -> 5M MSB onaylı doğrudan SELL!
    bars_5m.append(_bar(61, 2024.0, 2024.5, 2019.5, 2020.0, tf="5m", step_sec=300, start=start_5m))
    return htf_1h, bars_5m


def test_recep_mtf_5m_msb_entry_hybrid_tp_and_blocked_shield():
    htf_1h, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    strat = RecepHtfMsbStrategy()

    # 1. Sweep kapanışı sonrası MSB henüz kırılmamışken WAIT_ZONE dönmeli
    ctx_wait = StrategyContext(
        symbol="XAUUSD",
        timeframe="5m",
        bars=bars_5m[:61],
        live_price=bars_5m[60].close,
        htf_bars={"1h": htf_1h},
    )
    dec_wait = strat.evaluate(ctx_wait)
    assert dec_wait.setup == Direction.NONE
    assert dec_wait.stage_code == "WAIT_ZONE"
    assert dec_wait.score == 40

    # 2. 5M MSB kırılım mumunun (idx=61) kapanışında doğrudan SELL üretilmeli (retest beklenmez)
    ctx_ready = StrategyContext(
        symbol="XAUUSD",
        timeframe="5m",
        bars=bars_5m,
        live_price=bars_5m[-1].close,
        htf_bars={"1h": htf_1h},
        params={"skip_if_tp_blocked": False},
    )
    dec_ready = strat.evaluate(ctx_ready)
    assert dec_ready.setup == Direction.SELL
    assert dec_ready.stage_code == "READY"
    assert dec_ready.score == 85
    assert dec_ready.stop_loss is not None and dec_ready.stop_loss > 2034.0
    # Yakın dış likidite 2000 (<1.8R) bantta olmadığı için fallback 2.5R TP uygulanmalı
    risk = abs(dec_ready.entry_price - dec_ready.stop_loss)
    assert dec_ready.take_profit_1 == pytest.approx(dec_ready.entry_price - 2.5 * risk, rel=1e-4)

    # 3. skip_if_tp_blocked=True iken (<1.8R mesafede dış SL=2000 engeli varken) TP_BLOCKED dönmeli
    ctx_blocked = StrategyContext(
        symbol="XAUUSD",
        timeframe="5m",
        bars=bars_5m,
        live_price=bars_5m[-1].close,
        htf_bars={"1h": htf_1h},
        params={"skip_if_tp_blocked": True},
    )
    dec_blocked = strat.evaluate(ctx_blocked)
    assert dec_blocked.setup == Direction.NONE
    assert dec_blocked.stage_code == "TP_BLOCKED"

    # 4. Tek kaynaklı overlay katmanları doğrulanmalı
    ov = strat.build_overlays(ctx_ready, dec_ready)
    assert ov["suppress_setup_zone_box"] is True
    assert any(b["label"] == "5M MSB-" and b["role"] == "primary" for b in ov["bos_choch"])
    assert any("BSL Sweep" in l["label"] and l["role"] == "primary" for l in ov["liquidity"])
    assert len(ov["swings"]) > 0


def test_1h_15m_overlap_dedup_prioritizes_1h():
    htf_1h, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    # Aynı fiyat bölgesinde ve aynı kapanışta (23:45-00:00) 15M sweep'i simüle et
    htf_15m = [_bar(i, 2015, 2018, 2012, 2016, tf="15m", step_sec=900, start=htf_1h[15].timestamp) for i in range(40)]
    # İlk dış tepe/dip ve sweep (15m idx=35 -> 23:45 open, 00:00 close -> 1H ile aynı kapanış!)
    t_swp15 = htf_1h[23].timestamp + timedelta(minutes=45)
    htf_15m = []
    start_15 = t_swp15 - timedelta(minutes=15 * 24)
    specs15 = [
        (2010, 2015, 2008, 2012),
        (2012, 2020, 2011, 2015),  # 1 -> SH=2020
        (2015, 2018, 2010, 2011),
        (2011, 2013, 2004, 2005),
        (2005, 2008, 2000, 2003),  # 4 -> SL=2000
        (2003, 2010, 2002, 2008),
        (2008, 2012, 2006, 2010),
        (2010, 2015, 2008, 2012),
        (2012, 2023, 2011, 2022),  # 8 -> gövde kırılımı
        (2022, 2030.2, 2021, 2026),  # 9 -> 1. mum SH=2030.2
        (2026, 2028, 2022, 2024),  # 10 -> 2. mum
        (2024, 2027, 2021, 2023),  # 11 -> 3. mum
        (2023, 2026, 2021, 2024),  # 12 -> 4. mum
    ]
    while len(specs15) < 24:
        specs15.append((2024, 2027, 2022, 2025))
    specs15.append((2025, 2034.2, 2024, 2027))  # 24 -> 15M sweep @ t_swp15
    for idx, (o, h, l, c) in enumerate(specs15):
        htf_15m.append(_bar(idx, o, h, l, c, tf="15m", step_sec=900, start=start_15))

    strat = RecepHtfMsbStrategy()
    dec = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="5m",
            bars=bars_5m,
            live_price=bars_5m[-1].close,
            htf_bars={"1h": htf_1h, "15m": htf_15m},
            params={"htf_mode": "both"},
        )
    )
    assert dec.setup == Direction.SELL
    assert "1H Sweep" in dec.reason


def test_backtest_hook_and_modular_registry_discovery(tmp_path):
    reg = StrategyRegistry()
    entry = reg.get_entry("recep_htf_msb")
    assert entry is not None
    assert entry.is_builtin is False
    assert entry.instance.name == "Recep HTF/ MSB Stratejisi"
    assert entry.instance.recommended_timeframe == "5m"
    assert entry.instance.required_htf_timeframes() == ["1h", "15m"]

    htf_1h, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    req = BacktestRequest(symbol="XAUUSD", timeframe="5m", strategy_ids=["recep_htf_msb"])
    cache = _CausalPrecomputeCache(bars_5m)
    sig_fn, _ = _make_causal_signal_fn(
        entry.instance,
        bars_5m,
        req,
        {},
        cache,
        timeframe="5m",
        htf_datasets={"1h": htf_1h},
    )
    sig = sig_fn(len(bars_5m) - 1)
    assert sig is not None
    assert sig[0] == Direction.SELL
    assert sig[1] > 2034.0

    # Dry-run doğrulayıcı (Strateji Merkezi uyumluluğu)
    src = reg.get_source_code("recep_htf_msb")
    val = StrategyRegistry(strategies_dir=tmp_path).validate_custom_source(src)
    assert val["ok"] is True


def test_symmetric_bull_ssl_sweep_5m_msb_and_simulator_execution():
    # 1H: ilk SH=2030 (idx=2), SL=2010 (idx=5), sonra yeni dış SL=2000 (gövde <2010 + 4 mum),
    # ardından bar 23'te SSL=2000 altına 1996 fitiliyle inip 2003'te kapanan BULL sweep!
    specs_1h = [
        (2020, 2024, 2018, 2022),  # 0
        (2022, 2027, 2021, 2025),  # 1
        (2025, 2030, 2023, 2026),  # 2 -> SH0=2030
        (2026, 2028, 2020, 2021),  # 3
        (2021, 2022, 2014, 2015),  # 4
        (2015, 2017, 2010, 2013),  # 5 -> SL0=2010
        (2013, 2019, 2012, 2018),  # 6
        (2018, 2022, 2016, 2020),  # 7
        (2020, 2022, 2017, 2019),  # 8
        (2019, 2025, 2018, 2023),  # 9 -> son tepe adayı 2025
        (2023, 2024, 2012, 2013),  # 10
        (2013, 2014, 2007, 2008),  # 11 -> gövde < 2010
        (2008, 2009, 2000, 2003),  # 12 -> 1. mum (SL1=2000.0)
        (2003, 2006, 2001, 2004),  # 13 -> 2. mum
        (2004, 2007, 2002, 2005),  # 14 -> 3. mum
        (2005, 2008, 2002, 2006),  # 15 -> 4. mum: SL1=2000 & SH1=2025 onaylanır!
        (2006, 2010, 2004, 2009),  # 16
        (2009, 2012, 2006, 2008),  # 17
        (2008, 2011, 2005, 2007),  # 18
        (2007, 2010, 2004, 2006),  # 19
        (2006, 2009, 2003, 2005),  # 20
        (2005, 2008, 2002, 2004),  # 21
        (2004, 2007, 2001, 2003),  # 22
        (2003, 2005, 1996, 2003.5),  # 23 -> SSL=2000 BULL Sweep (fitil 1996, kapanış 2003.5 > 2000)
    ]
    htf_1h = [_bar(i, o, h, l, c, tf="1h", step_sec=3600) for i, (o, h, l, c) in enumerate(specs_1h)]

    swp_open = htf_1h[23].timestamp
    start_5m = swp_open - timedelta(hours=4)
    bars_5m: list[OHLCVBar] = []
    for i in range(48):
        mid = 2005.0 + (0.5 if i % 2 == 0 else -0.5)
        bars_5m.append(_bar(i, mid - 0.3, mid + 0.7, mid - 0.7, mid + 0.2, tf="5m", step_sec=300, start=start_5m))

    in_hour = [
        (2005.0, 2006.0, 2004.0, 2004.8),  # 48
        (2004.8, 2005.6, 2004.2, 2005.2),  # 49
        (2005.2, 2006.5, 2004.5, 2006.0),  # 50
        (2006.0, 2007.5, 2005.2, 2005.5),  # 51 -> 5M Swing High = 2007.5 (confirmed at 53)
        (2005.5, 2006.2, 2003.5, 2004.0),  # 52
        (2004.0, 2004.8, 2001.5, 2002.0),  # 53
        (2002.0, 2002.5, 1999.0, 1999.5),  # 54
        (1999.5, 2000.0, 1996.0, 1998.0),  # 55 -> Sweep dibi 1996.0
        (1998.0, 2001.0, 1997.5, 2000.5),  # 56
        (2000.5, 2003.0, 1999.5, 2002.0),  # 57
        (2002.0, 2004.0, 2001.0, 2003.0),  # 58
        (2003.0, 2004.5, 2002.0, 2003.5),  # 59 -> 1H bar 23 kapanışı
    ]
    for off, (o, h, l, c) in enumerate(in_hour):
        bars_5m.append(_bar(48 + off, o, h, l, c, tf="5m", step_sec=300, start=start_5m))

    # 60: 5M Bullish MSB (close=2009.0 > 2007.5)
    bars_5m.append(_bar(60, 2003.5, 2009.5, 2003.0, 2009.0, tf="5m", step_sec=300, start=start_5m))
    # 61..63: Sonraki mum açılışından dolum ve TP'ye gidiş (SH1=2025 ~ 1.2R değil: risk=13 -> 2025 = +1.23R,
    # oysa SH0=2030 (+1.6R), dolayısıyla [1.8, 3.5] dışında olduğu için 2.5R fallback = 2009 + 2.5*13.1 = 2041.7)
    bars_5m.append(_bar(61, 2009.0, 2026.0, 2008.5, 2025.0, tf="5m", step_sec=300, start=start_5m))
    bars_5m.append(_bar(62, 2025.0, 2045.0, 2024.0, 2044.0, tf="5m", step_sec=300, start=start_5m))

    strat = RecepHtfMsbStrategy()
    dec = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD",
            timeframe="5m",
            bars=bars_5m[:61],
            live_price=bars_5m[60].close,
            htf_bars={"1h": htf_1h},
        )
    )
    assert dec.setup == Direction.BUY
    assert dec.stage_code == "READY"
    assert dec.stop_loss is not None and dec.stop_loss < 1996.0

    # Tam kronolojik simülatörde TP1_HIT ile kapanmalı
    req = BacktestRequest(
        symbol="XAUUSD",
        timeframe="5m",
        strategy_ids=["recep_htf_msb"],
        use_calendar_shield=False,
        use_news_shield=False,
        use_dynamic_spread=False,
        slippage_pips=0.0,
    )
    res = _simulate_single_strategy(
        bars_5m,
        strat,
        req,
        {},
        _CausalPrecomputeCache(bars_5m),
        timeframe="5m",
        htf_datasets={"1h": htf_1h},
    )
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    assert tr["direction"] == "BUY"
    assert tr["exit_reason"] == "TP1_HIT"
    assert tr["pnl"] > 0


def test_paired_opposite_swing_rejects_prebroken_and_same_candle():
    """
    Yeni dış SH onaylanırken:
    - Outside-bar üzerinde `sl_idx == cand_sh_idx` (aynı mumda SH+SL) üretilmemeli,
    - `cand_sh_idx + 1 .. confirmed_idx` arasında zaten kırılmış karşıt dip SL olarak tescillenmemeli,
    - Dolayısıyla önceden kırılmış bir SL üzerinde sahte sweep üretilmemeli.
    """
    specs = [
        (2010, 2014, 2008, 2012),  # 0
        (2012, 2017, 2011, 2016),  # 1
        (2016, 2020, 2014, 2015),  # 2 -> SH0=2020
        (2015, 2018, 2010, 2011),  # 3
        (2011, 2012, 2004, 2005),  # 4
        (2005, 2007, 2000, 2003),  # 5 -> SL0=2000
        (2003, 2008, 2002, 2007),  # 6
        (2007, 2011, 2005, 2009),  # 7
        (2009, 2012, 2006, 2010),  # 8 -> boot_idx
        # Önce ilk dış yükseliş SH1=2028 (active_sh.idx=10 > active_sl.idx=5 yapmak için)
        (2010, 2023, 2009, 2022),  # 9 -> close > 2020
        (2022, 2028, 2020, 2025),  # 10 -> SH1=2028 (1. mum)
        (2025, 2027, 2021, 2023),  # 11 -> 2. mum
        (2023, 2026, 2020, 2022),  # 12 -> 3. mum
        (2022, 2025, 2019, 2021),  # 13 -> 4. mum (SH1 onay)
        # Şimdi idx=14'te sığ bir dip (2018) ve idx=15'te outside-bar kırılım (high=2036, low=2017, close=2032),
        # ardından idx=16..18 fiyat hızla 2012'ye düşerek hem 2018'i hem 2017'yi kırar!
        (2021, 2024, 2018, 2023),  # 14 -> aday dip 2018
        (2023, 2036, 2017, 2032),  # 15 -> outside-bar zirve 2036 (1. mum)
        (2032, 2034, 2015, 2016),  # 16 -> 2. mum (2018 ve 2017 kırıldı!)
        (2016, 2020, 2013, 2014),  # 17 -> 3. mum
        (2014, 2019, 2012, 2015),  # 18 -> 4. mum (SH2=2036 onaylanır)
        # 19: 2017 altında fitil, üstünde kapanış — eğer 2018/2017 hatalı tescillenseydi sahte SSL sweep olurdu!
        (2015, 2020, 2014, 2019),  # 19
    ]
    bars = [_bar(i, o, h, l, c, tf="1h", step_sec=3600) for i, (o, h, l, c) in enumerate(specs)]
    sws = detect_external_swings_4bar(bars, confirm_bars=4)

    # Aynı mumda hem H hem L olmamalı
    seen_indices: set[int] = set()
    for s in sws:
        assert s.idx not in seen_indices
        seen_indices.add(s.idx)
        # Onay anına kadar hiçbir dış swing ihlal edilmiş olmamalı
        if s.kind == "H":
            assert all(bars[k].high <= s.price for k in range(s.idx + 1, s.confirmed_idx + 1))
        else:
            assert all(bars[k].low >= s.price for k in range(s.idx + 1, s.confirmed_idx + 1))
        # 4 mum kuralı her swing için sağlanmalı
        assert (s.confirmed_idx - s.idx + 1) >= 4

    # Kırılmış 2018 veya 2017 dip olarak eklenmemeli ve bar 19 sahte sweep üretmemeli
    assert all(not (s.kind == "L" and s.price in (2018.0, 2017.0)) for s in sws)
    sweeps = detect_valid_htf_sweeps(bars, sws, "1h", max_lookback=72)
    assert all(swp.sweep_idx != 19 for swp in sweeps)


def test_dual_break_preserves_active_opposite_breakdown():
    """`up_break` onaylandığı barda aktif bir `down_break` varsa haksız yere sıfırlanmamalı."""
    specs = [
        (2010, 2014, 2008, 2012),  # 0
        (2012, 2017, 2011, 2016),  # 1
        (2016, 2020, 2014, 2015),  # 2 -> SH0=2020
        (2015, 2018, 2010, 2011),  # 3
        (2011, 2012, 2004, 2005),  # 4
        (2005, 2007, 2000, 2003),  # 5 -> SL0=2000
        (2003, 2008, 2002, 2007),  # 6
        (2007, 2011, 2005, 2009),  # 7
        (2009, 2012, 2006, 2010),  # 8 -> boot_idx
        (2010, 2026, 2009, 2023),  # 9 -> up_break (1. mum SH1=2026)
        (2023, 2024, 1995, 1997),  # 10 -> 2. mum SH1, aynı zamanda down_break (<2000, 1. mum SL1=1995)
        (1997, 2002, 1996, 2001),  # 11 -> 3. mum SH1, 2. mum SL1
        (2001, 2004, 1997, 2002),  # 12 -> 4. mum SH1 onaylanır! (3. mum SL1 hâlâ aktif olmalı)
        (2002, 2005, 1998, 2003),  # 13 -> 4. mum SL1=1995 onaylanmalı!
    ]
    bars = [_bar(i, o, h, l, c, tf="1h", step_sec=3600) for i, (o, h, l, c) in enumerate(specs)]
    sws = detect_external_swings_4bar(bars, confirm_bars=4)
    assert any(s.kind == "H" and s.price == 2026.0 and s.confirmed_idx == 12 for s in sws)
    assert any(s.kind == "L" and s.price == 1995.0 and s.confirmed_idx == 13 for s in sws)


def test_stale_pre_close_5m_msb_rejected_while_closing_bar_msb_accepted():
    """
    1H sweep mumu (idx=48..59) kapanmadan önce (ör. idx=58'de) 5M MSB seviyesi çoktan
    kapanışla kırıldıysa `reject_pre_close_msb=True` bu bayat girişi elemeli;
    ancak kırılım tam 1H kapanış 5M mumunda (idx=59) ilk kez oluyorsa kabul etmeli.
    """
    htf_1h, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    strat = RecepHtfMsbStrategy()

    # Senaryo A: idx=58'de (1H kapanışından 1 bar önce) 2022.0 altında kapanış (bayat kırılım)
    stale_5m = list(bars_5m[:60])
    b58 = stale_5m[58]
    b59 = stale_5m[59]
    stale_5m[58] = OHLCVBar(
        symbol=b58.symbol, timeframe="5m", timestamp=b58.timestamp,
        open=2027.0, high=2027.5, low=2020.5, close=2021.0, volume=100.0,
    )
    stale_5m[59] = OHLCVBar(
        symbol=b59.symbol, timeframe="5m", timestamp=b59.timestamp,
        open=2021.0, high=2022.0, low=2019.0, close=2020.0, volume=100.0,
    )
    dec_reject = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD", timeframe="5m", bars=stale_5m, live_price=2020.0,
            htf_bars={"1h": htf_1h}, params={"reject_pre_close_msb": True},
        )
    )
    assert dec_reject.setup == Direction.NONE

    # Parametre False yapılırsa bayat kırılım yine de tetiklenebilir
    dec_allow = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD", timeframe="5m", bars=stale_5m, live_price=2020.0,
            htf_bars={"1h": htf_1h}, params={"reject_pre_close_msb": False},
        )
    )
    assert dec_allow.setup == Direction.SELL

    # Senaryo B: İlk kırılım tam 1H kapanış 5M mumunda (idx=59) gerçekleşirse kabul edilmeli
    fresh_close_5m = list(bars_5m[:60])
    fresh_close_5m[59] = OHLCVBar(
        symbol=b59.symbol, timeframe="5m", timestamp=b59.timestamp,
        open=2027.5, high=2028.0, low=2019.5, close=2020.5, volume=100.0,
    )
    dec_fresh = strat.evaluate(
        StrategyContext(
            symbol="XAUUSD", timeframe="5m", bars=fresh_close_5m, live_price=2020.5,
            htf_bars={"1h": htf_1h}, params={"reject_pre_close_msb": True},
        )
    )
    assert dec_fresh.setup == Direction.SELL
    assert dec_fresh.stage_code == "READY"


def test_live_evaluate_and_backtest_signal_fn_exact_parity():
    """Aynı nedensel HTF verisi üzerinde canlı `evaluate()` ile backtest `signal_fn` bar-bar birebir eşleşmeli."""
    htf_1h, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    # Ek olarak 5M serisini birkaç bar uzat
    last = bars_5m[-1]
    extra = [
        _bar(k, 2020.0 - k * 0.5, 2021.0 - k * 0.5, 2018.0 - k * 0.5, 2019.0 - k * 0.5,
             tf="5m", step_sec=300, start=last.timestamp + timedelta(minutes=5))
        for k in range(5)
    ]
    full_5m = bars_5m + extra

    strat = RecepHtfMsbStrategy()
    req = BacktestRequest(symbol="XAUUSD", timeframe="5m", strategy_ids=["recep_htf_msb"])
    cache = _CausalPrecomputeCache(full_5m)
    bt_fn, _ = _make_causal_signal_fn(
        strat, full_5m, req, {}, cache, timeframe="5m", htf_datasets={"1h": htf_1h}
    )

    for i in range(40, len(full_5m)):
        sub5 = full_5m[: i + 1]
        causal_htf = filter_closed_htf_bars({"1h": htf_1h}, ltf_timeframe="5m", eval_bars=sub5)
        dec = strat.evaluate(
            StrategyContext(
                symbol="XAUUSD", timeframe="5m", bars=sub5, live_price=sub5[-1].close, htf_bars=causal_htf
            )
        )
        bt_sig = bt_fn(i)
        live_dir = dec.setup if dec.setup in (Direction.BUY, Direction.SELL) else None
        bt_dir = bt_sig[0] if bt_sig is not None else None
        assert live_dir == bt_dir, f"Bar {i} canlı={live_dir} != backtest={bt_dir}"
        if bt_sig is not None:
            assert dec.stop_loss == pytest.approx(bt_sig[1], rel=1e-5)
            assert dec.take_profit_1 == pytest.approx(bt_sig[4], rel=1e-5)


def test_htf_inspection_keeps_held_sweeps_and_5m_overlay_no_zero_width():
    """
    1. 1H inceleme görünümünde `sweep_protect_bars` (4 mum) boyunca korunan başarılı geçmiş sweep,
       günler sonra fiyat geri dönüp aşsa bile grafikte görünmeye devam etmeli.
    2. 5M görünümünde kurulum yokken üretilen HTF sweep çizgilerinde asla `start_time >= end_time`
       sıfır genişlikli çizgi olmamalı.
    """
    bars_1h = _build_htf_series_with_internal_and_sweep(invalidate_after=False)
    # Bar 23 geçerli sweep (extreme=2034). Bar 24..28 boyunca 2034 aşılmaz (5 mum korundu -> başarılı!)
    # Bar 29'da fiyat geri gelip 2040 yapar -> incelemede bar 23 hâlâ görünmeli!
    t0 = bars_1h[0].timestamp
    for idx, (o, h, l, c) in enumerate(
        [
            (2027, 2029, 2020, 2021),  # 24 (+1)
            (2021, 2023, 2015, 2016),  # 25 (+2)
            (2016, 2019, 2014, 2018),  # 26 (+3)
            (2018, 2025, 2017, 2024),  # 27 (+4 -> 4 mum koruma tamam!)
            (2024, 2032, 2023, 2031),  # 28 (+5)
            (2031, 2040, 2030, 2038),  # 29 (+6 -> 2034 aşıldı ama geçmiş başarılı sweep korunmalı)
        ],
        start=24,
    ):
        bars_1h.append(_bar(idx, o, h, l, c, tf="1h", step_sec=3600, start=t0))
    # 40 bar sınırını aşmak için başına değil sonuna güvenli konsolidasyon ekle
    for idx in range(30, 44):
        bars_1h.append(_bar(idx, 2036, 2039, 2034, 2037, tf="1h", step_sec=3600, start=t0))

    strat = RecepHtfMsbStrategy()
    ctx_1h = StrategyContext(symbol="XAUUSD", timeframe="1h", bars=bars_1h, live_price=bars_1h[-1].close)
    dec_1h = strat.evaluate(ctx_1h)
    ov_1h = strat.build_overlays(ctx_1h, dec_1h)
    assert any(l["price"] == 2030.0 and "BSL Sweep" in l["label"] for l in ov_1h["liquidity"])
    assert any(m["text"] == "SWP 1H" for m in ov_1h["markers"])

    # 5M görünümünde HTF sweep pencere öncesinde kalmışsa sıfır genişlikli çizgi çıkmamalı
    htf_1h_clean, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    # 5M penceresini sweep'ten 4 saat sonrasına kaydır (aktif kurulum yok)
    late_start = htf_1h_clean[23].timestamp + timedelta(hours=5)
    late_5m = [
        _bar(k, 2025.0, 2026.0, 2024.0, 2025.5, tf="5m", step_sec=300, start=late_start)
        for k in range(50)
    ]
    ctx_5m = StrategyContext(
        symbol="XAUUSD", timeframe="5m", bars=late_5m, live_price=late_5m[-1].close, htf_bars={"1h": htf_1h_clean}
    )
    dec_5m = strat.evaluate(ctx_5m)
    ov_5m = strat.build_overlays(ctx_5m, dec_5m)
    for lq in ov_5m["liquidity"]:
        assert lq["end_time"] > lq["start_time"], f"Sıfır genişlikli overlay çizgisi: {lq}"


def test_recep_all_timeframes_use_own_external_swings_and_never_generic_smc():
    """
    1m, 30m, 4h, 1d ve HTF verisiz 5m seçildiğinde Recep stratejisi asla genel SMC
    fallback'ine (iç yapılı fraktal swing / FVG / OB / BOS) düşmemeli; yalnızca
    kendi 4-mum dış swing + geçerli sweep katmanlarını döndürmelidir.
    """
    strat = RecepHtfMsbStrategy()
    base_1h = _build_htf_series_with_internal_and_sweep(invalidate_after=False)
    t0 = base_1h[0].timestamp
    for tf, step_sec in [("1m", 60), ("30m", 1800), ("4h", 14400), ("1d", 86400), ("5m", 300)]:
        bars_tf = [
            _bar(i, b.open, b.high, b.low, b.close, tf=tf, step_sec=step_sec, start=t0)
            for i, b in enumerate(base_1h)
        ]
        # 40 mum sınırını aşmak için sonuna sakin konsolidasyon ekle (iç yapı 2015/2005 hâlâ dışlanmalı!)
        for k in range(len(bars_tf), 44):
            bars_tf.append(_bar(k, 2025, 2028, 2023, 2026, tf=tf, step_sec=step_sec, start=t0))

        ctx = StrategyContext(symbol="XAUUSD", timeframe=tf, bars=bars_tf, live_price=bars_tf[-1].close)
        dec = strat.evaluate(ctx)
        ov = strat.build_overlays(ctx, dec)

        # Genel SMC'ye ait FVG/OB/BOS asla üretilmemeli
        assert ov["fvgs"] == []
        assert ov["obs"] == []
        assert ov["bos_choch"] == []
        # İç yapı tepe 2015.0 ve iç yapı dip 2005.0 kesinlikle dış swing listesine girmemeli!
        sw_prices = [s["price"] for s in ov["swings"]]
        assert 2030.0 in sw_prices
        assert 2015.0 not in sw_prices
        assert 2005.0 not in sw_prices
        # Geçerli sweep (2030.0) kendi TF etiketiyle görünmeli
        assert any(l["price"] == 2030.0 and tf.upper() in l["label"] for l in ov["liquidity"])
        assert any(m["text"] == f"SWP {tf.upper()}" for m in ov["markers"])


def test_recep_ready_tp_target_positive_width_and_wait_zone_swp_marker():
    """
    1. WAIT_ZONE durumunda SWP oku ve Sweep Ekstremi (SL Ref) çizgisi üretilmeli.
    2. READY durumunda karşı dış likidite TP bulunduğunda Hedef BSL/SSL çizgisi
       sıfır genişlikte (start_time == end_time) olmamalı.
    """
    htf_1h, bars_5m = _build_mtf_5m_and_htf_for_msb_test()
    strat = RecepHtfMsbStrategy()

    # 1. WAIT_ZONE kontrolü
    ctx_wait = StrategyContext(
        symbol="XAUUSD",
        timeframe="5m",
        bars=bars_5m[:61],
        live_price=bars_5m[60].close,
        htf_bars={"1h": htf_1h},
    )
    dec_wait = strat.evaluate(ctx_wait)
    assert dec_wait.stage_code == "WAIT_ZONE"
    ov_wait = strat.build_overlays(ctx_wait, dec_wait)
    assert any(l["label"] == "Sweep Ekstremi (SL Ref)" and l["end_time"] > l["start_time"] for l in ov_wait["liquidity"])
    assert any("SWP 1H" in m["text"] for m in ov_wait["markers"])

    # 2. READY durumunda karşı dış SSL (2000.0) [1.2R..3.5R] bandına girsin diye min_target_rr=1.2 ile test
    ctx_ready = StrategyContext(
        symbol="XAUUSD",
        timeframe="5m",
        bars=bars_5m,
        live_price=bars_5m[-1].close,
        htf_bars={"1h": htf_1h},
        params={"min_target_rr": 1.2, "skip_if_tp_blocked": False},
    )
    dec_ready = strat.evaluate(ctx_ready)
    assert dec_ready.stage_code == "READY"
    ov_ready = strat.build_overlays(ctx_ready, dec_ready)
    tp_lines = [l for l in ov_ready["liquidity"] if l["label"].startswith("Hedef SSL")]
    assert len(tp_lines) == 1
    assert tp_lines[0]["end_time"] > tp_lines[0]["start_time"]


def test_visible_window_trim_drops_offscreen_liquidity_and_syncs_counts():
    """Görünür pencere öncesinde bitmiş eski sweep çizgileri kırpılmalı ve layers_meta sayacı eşitlenmeli."""
    from app.backend.engine.chart_overlays import build_strategy_chart_bundle

    bars_1h = _build_htf_series_with_internal_and_sweep(invalidate_after=False)
    t0 = bars_1h[0].timestamp
    for k in range(len(bars_1h), 60):
        bars_1h.append(_bar(k, 2025, 2028, 2023, 2026, tf="1h", step_sec=3600, start=t0))

    strat = RecepHtfMsbStrategy()
    # Görünür pencere bar 35'ten başlasın -> bar 23'teki sweep tamamen pencere öncesinde!
    vis_start = int(bars_1h[35].timestamp.timestamp())
    _, ov = build_strategy_chart_bundle(
        strat,
        symbol="XAUUSD",
        timeframe="1h",
        bars=bars_1h,
        visible_start_time=vis_start,
    )
    assert ov["liquidity"] == []
    assert ov["markers"] == []
    meta_by_key = {m["key"]: m["count"] for m in ov["layers_meta"]}
    assert meta_by_key["liquidity"] == 0
    assert meta_by_key["markers"] == 0



