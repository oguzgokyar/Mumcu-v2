import React, { useEffect, useRef } from 'react';
import {
  ColorType,
  CrosshairMode,
  LineStyle,
  createChart,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type SeriesMarker,
  type TickMarkType,
  type Time,
} from 'lightweight-charts';
import {
  SmcVisualPrimitive,
  type SetupHighlight,
} from './SmcChartPrimitives';
import type { BacktestTrade, BarData, LiveTick, SmcOverlays, TradeItem } from '../types';
import {
  formatChartCrosshairTime,
  formatChartTickMark,
  getTimezoneShortLabel,
  type ChartTimezoneId,
} from '../utils/timezone';

export interface LayerVisibility {
  fvg: boolean;
  ob: boolean;
  bos: boolean;
  swings: boolean;
  liquidity: boolean;
  indicators?: boolean;
  markers?: boolean;
  rrBox?: boolean;
}

interface Props {
  chartKey: string;
  strategyId?: string | null;
  bars: BarData[];
  overlays?: SmcOverlays | null;
  layers: LayerVisibility;
  cleanChart?: boolean;
  liveTick?: LiveTick | null;
  digits?: number;
  timezone?: ChartTimezoneId;
  sourceLabel?: string;
  onBarRollover?: () => void;
  setupHighlight?: SetupHighlight | null;
  openPositions?: TradeItem[];
  backtestTrades?: BacktestTrade[];
  selectedTrade?: BacktestTrade | null;
  showAllTrades?: boolean;
  focusTrade?: BacktestTrade | null;
  focusAnchorEpoch?: { start: number; end?: number } | null;
  focusPaddingBars?: number;
  height?: number;
}

function findBarLogicalIndex(sortedTimes: number[], epochSec: number): number {
  const n = sortedTimes.length;
  if (n === 0) return 0;
  if (epochSec <= sortedTimes[0]) return 0;
  if (epochSec >= sortedTimes[n - 1]) return n - 1;
  let lo = 0;
  let hi = n - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (sortedTimes[mid] <= epochSec) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

export const ChartCanvas: React.FC<Props> = ({
  chartKey,
  strategyId = null,
  bars,
  overlays,
  layers,
  cleanChart = false,
  liveTick,
  digits = 2,
  timezone = 'Europe/Istanbul',
  sourceLabel,
  onBarRollover,
  setupHighlight = null,
  openPositions = [],
  backtestTrades = [],
  selectedTrade = null,
  showAllTrades = true,
  focusTrade = null,
  focusAnchorEpoch = null,
  focusPaddingBars = 28,
  height = 480,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const primitiveRef = useRef<SmcVisualPrimitive | null>(null);
  const indicatorSeriesRef = useRef<Array<ISeriesApi<'Line'>>>([]);
  const priceLinesRef = useRef<IPriceLine[]>([]);
  const lastKeyRef = useRef<string>('');
  const lastBarRef = useRef<BarData | null>(null);
  const barStepRef = useRef<number>(900);
  const lastRolloverRef = useRef<number>(0);
  const rolloverTimerRef = useRef<number | null>(null);
  const onBarRolloverRef = useRef(onBarRollover);
  onBarRolloverRef.current = onBarRollover;

  // 1. Chart + SmcVisualPrimitive + ResizeObserver
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: '#0a0f1a' },
        textColor: '#94a3b8',
        fontFamily: 'JetBrains Mono, ui-monospace, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(30, 41, 59, 0.28)' },
        horzLines: { color: 'rgba(30, 41, 59, 0.28)' },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: 'rgba(30, 41, 59, 0.8)',
        scaleMargins: { top: 0.1, bottom: 0.1 },
      },
      localization: {
        locale: 'tr-TR',
        timeFormatter: (time: Time) => formatChartCrosshairTime(time, timezone),
      },
      timeScale: {
        borderColor: 'rgba(30, 41, 59, 0.8)',
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 10,
        tickMarkFormatter: (time: Time, tickMarkType: TickMarkType) =>
          formatChartTickMark(time, tickMarkType, timezone),
      },
      width: el.clientWidth || 600,
      height,
    });

    const candle = chart.addCandlestickSeries({
      upColor: '#10b981',
      downColor: '#ef4444',
      borderUpColor: '#10b981',
      borderDownColor: '#ef4444',
      wickUpColor: '#10b981',
      wickDownColor: '#ef4444',
    });

    const primitive = new SmcVisualPrimitive({
      strategyId: null,
      overlays: null,
      layers: { fvg: true, ob: true, bos: true, liquidity: true, rrBox: true },
      cleanChart: false,
      setup: null,
      openPositions: [],
      selectedTrade: null,
      allTrades: [],
      showAllTrades: true,
      digits,
      barTimes: [],
      lastBarTime: null,
      barIntervalSec: 900,
    });
    candle.attachPrimitive(primitive);

    chartRef.current = chart;
    candleRef.current = candle;
    primitiveRef.current = primitive;

    let rafId = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        if (!el || !chartRef.current) return;
        const w = el.clientWidth;
        const h = el.clientHeight || height;
        if (w > 0 && h > 0) {
          chartRef.current.applyOptions({ width: w, height: h });
        }
      });
    });
    ro.observe(el);

    return () => {
      cancelAnimationFrame(rafId);
      if (rolloverTimerRef.current !== null) {
        window.clearTimeout(rolloverTimerRef.current);
        rolloverTimerRef.current = null;
      }
      ro.disconnect();
      try {
        candle.detachPrimitive(primitive);
      } catch {
        // ignore
      }
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      primitiveRef.current = null;
      indicatorSeriesRef.current = [];
      priceLinesRef.current = [];
    };
  }, [height]);

  // 1b. Saat dilimi değiştiğinde grafiği sıfırlamadan zaman eksenini güncelle
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.applyOptions({
      localization: {
        locale: 'tr-TR',
        timeFormatter: (time: Time) => formatChartCrosshairTime(time, timezone),
      },
      timeScale: {
        tickMarkFormatter: (time: Time, tickMarkType: TickMarkType) =>
          formatChartTickMark(time, tickMarkType, timezone),
      },
    });
  }, [timezone]);

  // 2. Mumlar + Primitive güncelleme + Fiyat ekseni çizgileri + Swings markerları
  useEffect(() => {
    const chart = chartRef.current;
    const candle = candleRef.current;
    const primitive = primitiveRef.current;
    if (!chart || !candle || !primitive) return;

    candle.applyOptions({
      priceFormat: {
        type: 'price',
        precision: digits,
        minMove: Number((1 / Math.pow(10, digits)).toFixed(digits)),
      },
    });

    const dedup = new Map<number, BarData>();
    for (const b of bars) dedup.set(b.time, b);
    const sorted = Array.from(dedup.values()).sort((a, b) => a.time - b.time);

    candle.setData(
      sorted.map((b) => ({
        time: b.time as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
    );

    const lastBar = sorted.length > 0 ? { ...sorted[sorted.length - 1] } : null;
    lastBarRef.current = lastBar;

    let barStep = 900;
    if (sorted.length >= 2) {
      const diffs = [];
      for (let k = Math.max(1, sorted.length - 20); k < sorted.length; k++) {
        const d = sorted[k].time - sorted[k - 1].time;
        if (d > 0) diffs.push(d);
      }
      if (diffs.length > 0) {
        diffs.sort((a, b) => a - b);
        barStep = diffs[Math.floor(diffs.length / 2)];
      }
    }
    barStepRef.current = barStep;

    // Canvas Primitive durumunu güncelle (Dolgulu FVG/OB, BOS/CHoCH, Kurulum POI, R:R Kutusu)
    const barTimes = sorted.map((b) => b.time);
    const showRR = layers.rrBox !== false;
    primitive.updateState({
      strategyId: strategyId ?? overlays?.strategy_id ?? null,
      overlays: overlays ?? null,
      layers: {
        fvg: layers.fvg,
        ob: layers.ob,
        bos: layers.bos,
        liquidity: layers.liquidity,
        rrBox: showRR,
      },
      cleanChart,
      setup: setupHighlight,
      openPositions,
      selectedTrade,
      allTrades: backtestTrades,
      showAllTrades,
      digits,
      barTimes,
      lastBarTime: lastBar?.time ?? null,
      barIntervalSec: barStep,
    });

    // Gösterge çizgileri (örn. 200MA & 5MA, HTF H/L)
    for (const ln of indicatorSeriesRef.current) {
      try {
        chart.removeSeries(ln);
      } catch {
        // ignore
      }
    }
    indicatorSeriesRef.current = [];
    if (!cleanChart && layers.indicators !== false && overlays?.indicator_lines?.length) {
      for (const specLine of overlays.indicator_lines) {
        if (!specLine.points || specLine.points.length === 0) continue;
        const ptMap = new Map<number, number>();
        for (const pt of specLine.points) {
          if (Number.isFinite(pt.time) && Number.isFinite(pt.value)) {
            ptMap.set(pt.time, pt.value);
          }
        }
        const cleanPts = Array.from(ptMap.entries())
          .sort((a, b) => a[0] - b[0])
          .map(([t, v]) => ({ time: t as Time, value: v }));
        if (cleanPts.length === 0) continue;
        const ls = chart.addLineSeries({
          color: specLine.color,
          lineWidth: (specLine.lineWidth === 2 ? 2 : 1) as 1 | 2,
          title: specLine.label,
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: false,
        });
        ls.setData(cleanPts);
        indicatorSeriesRef.current.push(ls);
      }
    }

    // Markerlar: Strateji özel marker'ları (SWEEP, MSB, RSI2) + Swings (aktifse tümü görünür)
    const markers: SeriesMarker<Time>[] = [];
    const barTimeSet = new Set(barTimes);
    const firstBarT = barTimes.length > 0 ? barTimes[0] : null;
    const lastBarT = barTimes.length > 0 ? barTimes[barTimes.length - 1] : null;
    const resolveMarkerTime = (t: number): number | null => {
      if (firstBarT === null || lastBarT === null) return null;
      if (barTimeSet.has(t)) return t;
      if (t < firstBarT - barStep || t > lastBarT + barStep) return null;
      const idx = findBarLogicalIndex(barTimes, t);
      return barTimes[idx] ?? null;
    };

    if (!cleanChart && overlays && layers.markers !== false && overlays.markers?.length) {
      for (const mk of overlays.markers.slice(-60)) {
        const snapped = resolveMarkerTime(mk.time);
        if (snapped === null) continue;
        markers.push({
          time: snapped as Time,
          position: mk.position,
          shape: mk.shape,
          color: mk.color,
          text: mk.text,
        });
      }
    }
    if (!cleanChart && overlays && layers.swings && overlays.swings?.length) {
      for (const sw of overlays.swings.slice(-60)) {
        const snapped = resolveMarkerTime(sw.time);
        if (snapped === null) continue;
        markers.push({
          time: snapped as Time,
          position: sw.direction === 'high' ? 'aboveBar' : 'belowBar',
          shape: 'circle',
          color:
            sw.color ??
            (sw.direction === 'high' ? 'rgba(244, 63, 94, 0.85)' : 'rgba(16, 185, 129, 0.85)'),
          text: sw.label,
        });
      }
    }
    markers.sort((a, b) => Number(a.time) - Number(b.time));
    candle.setMarkers(markers);

    // Fiyat ekseni çizgileri (temiz sağ eksen etiketleri)
    for (const pl of priceLinesRef.current) {
      try {
        candle.removePriceLine(pl);
      } catch {
        // ignore
      }
    }
    priceLinesRef.current = [];

    const addAxisLine = (price: number, color: string, title: string, style: LineStyle) => {
      const pl = candle.createPriceLine({
        price,
        color,
        lineWidth: 1,
        lineStyle: style,
        axisLabelVisible: true,
        title,
      });
      priceLinesRef.current.push(pl);
    };

    if (!cleanChart && selectedTrade) {
      addAxisLine(selectedTrade.entry_price, 'rgba(96, 165, 250, 0.65)', `GİRİŞ #${selectedTrade.id}`, LineStyle.Dotted);
      addAxisLine(selectedTrade.stop_loss, 'rgba(244, 63, 94, 0.65)', 'SL', LineStyle.Dotted);
      addAxisLine(selectedTrade.take_profit, 'rgba(16, 185, 129, 0.65)', 'TP', LineStyle.Dotted);
    } else if (!cleanChart && showRR) {
      const activeOpen =
        openPositions.find((p) => strategyId && p.strategy_id === strategyId) || openPositions[0];
      if (activeOpen) {
        addAxisLine(activeOpen.entry_price, 'rgba(96, 165, 250, 0.65)', `AÇIK #${activeOpen.id}`, LineStyle.Dotted);
        addAxisLine(activeOpen.stop_loss, 'rgba(244, 63, 94, 0.65)', 'Açık SL', LineStyle.Dashed);
        addAxisLine(activeOpen.take_profit, 'rgba(16, 185, 129, 0.65)', 'Açık TP', LineStyle.Dashed);
      } else if (setupHighlight?.sl && setupHighlight?.tp1) {
        if (setupHighlight.entry) {
          addAxisLine(setupHighlight.entry, 'rgba(96, 165, 250, 0.65)', 'Giriş', LineStyle.Dotted);
        }
        addAxisLine(setupHighlight.sl, 'rgba(244, 63, 94, 0.65)', 'Kurulum SL', LineStyle.Dashed);
        addAxisLine(setupHighlight.tp1, 'rgba(16, 185, 129, 0.65)', 'Kurulum TP1', LineStyle.Dashed);
      }
    }

    // Yeni grafik anahtarında autoScale + mantıksal mum indeksiyle (gece/hafta sonu boşluğundan etkilenmeyen) pencere
    if (lastKeyRef.current !== chartKey && sorted.length > 0) {
      lastKeyRef.current = chartKey;
      chart.priceScale('right').applyOptions({ autoScale: true });
      const anchorStart = focusAnchorEpoch?.start ?? focusTrade?.entry_time;
      const anchorEnd = focusAnchorEpoch?.end ?? focusTrade?.exit_time ?? anchorStart;
      if (anchorStart != null && anchorEnd != null) {
        const i1 = findBarLogicalIndex(barTimes, anchorStart);
        const i2 = Math.max(i1, findBarLogicalIndex(barTimes, anchorEnd));
        const pad = Math.max(10, focusPaddingBars);
        chart.timeScale().setVisibleLogicalRange({
          from: Math.max(-2, i1 - pad),
          to: i2 + pad,
        });
      } else if (sorted.length > 140) {
        chart.timeScale().setVisibleLogicalRange({
          from: sorted.length - 120,
          to: sorted.length + 10,
        });
      } else {
        chart.timeScale().fitContent();
      }
    }
  }, [
    chartKey,
    strategyId,
    bars,
    overlays,
    layers,
    cleanChart,
    digits,
    setupHighlight,
    openPositions,
    backtestTrades,
    selectedTrade,
    showAllTrades,
    focusTrade,
    focusAnchorEpoch,
    focusPaddingBars,
  ]);

  // 3. Canlı WS tick güncellemesi (mum sınırı rollover + 250ms pencere iğne koruması, zoom korunur)
  useEffect(() => {
    const candle = candleRef.current;
    const last = lastBarRef.current;
    if (!candle || !last || !liveTick || liveTick.mid <= 0) return;

    const step = barStepRef.current || 900;
    const tickEpoch = Math.floor(liveTick.epoch || Date.now() / 1000);
    const tickHigh =
      liveTick.window_high != null ? Math.max(liveTick.mid, liveTick.window_high) : liveTick.mid;
    const tickLow =
      liveTick.window_low != null ? Math.min(liveTick.mid, liveTick.window_low) : liveTick.mid;

    const elapsed = tickEpoch - last.time;
    // Eski/gecikmiş tick mevcut mumdan önceki bir döneme aitse yoksay
    if (elapsed < 0) return;

    // Yeni mum periyoduna geçildiyse (1D dahil): kapanmış önceki mumu ezme, yeni mum aç ve REST senkronu iste
    if (elapsed >= step) {
      // Büyük veri/hafta sonu boşluğunda düz hayalet mum enjekte etme; yalnızca REST senkronu iste
      if (elapsed > step * 12) {
        if (lastRolloverRef.current !== tickEpoch && onBarRolloverRef.current) {
          lastRolloverRef.current = tickEpoch;
          if (rolloverTimerRef.current !== null) {
            window.clearTimeout(rolloverTimerRef.current);
          }
          rolloverTimerRef.current = window.setTimeout(() => {
            rolloverTimerRef.current = null;
            onBarRolloverRef.current?.();
          }, 1500);
        }
        return;
      }
      const nextTime = last.time + Math.floor(elapsed / step) * step;
      const nextBar: BarData = {
        time: nextTime,
        open: liveTick.mid,
        high: tickHigh,
        low: tickLow,
        close: liveTick.mid,
        volume: 0,
        is_open: true,
      };
      lastBarRef.current = nextBar;
      candle.update({
        time: nextBar.time as Time,
        open: nextBar.open,
        high: nextBar.high,
        low: nextBar.low,
        close: nextBar.close,
      });
      if (lastRolloverRef.current !== nextTime && onBarRolloverRef.current) {
        lastRolloverRef.current = nextTime;
        if (rolloverTimerRef.current !== null) {
          window.clearTimeout(rolloverTimerRef.current);
        }
        rolloverTimerRef.current = window.setTimeout(() => {
          rolloverTimerRef.current = null;
          onBarRolloverRef.current?.();
        }, 1500);
      }
      return;
    }

    const updated: BarData = {
      ...last,
      close: liveTick.mid,
      high: Math.max(last.high, tickHigh),
      low: Math.min(last.low, tickLow),
    };
    lastBarRef.current = updated;
    candle.update({
      time: updated.time as Time,
      open: updated.open,
      high: updated.high,
      low: updated.low,
      close: updated.close,
    });
  }, [liveTick]);

  // 4. Seçili işleme / sinyale mantıksal mum indeksiyle odaklanma (gece/hafta sonu boşluklarından bağımsız tam ±N mum)
  useEffect(() => {
    if (!chartRef.current || bars.length === 0) return;
    const anchorStart = focusAnchorEpoch?.start ?? focusTrade?.entry_time;
    const anchorEnd = focusAnchorEpoch?.end ?? focusTrade?.exit_time ?? anchorStart;
    if (anchorStart == null || anchorEnd == null) return;

    const sortedTimes = Array.from(new Set(bars.map((b) => b.time))).sort((a, b) => a - b);
    if (sortedTimes.length === 0) return;
    if (anchorEnd < sortedTimes[0] && !focusAnchorEpoch) return;

    const i1 = findBarLogicalIndex(sortedTimes, anchorStart);
    const i2 = Math.max(i1, findBarLogicalIndex(sortedTimes, anchorEnd));
    const pad = Math.max(10, focusPaddingBars);
    chartRef.current.priceScale('right').applyOptions({ autoScale: true });
    chartRef.current.timeScale().setVisibleLogicalRange({
      from: Math.max(-2, i1 - pad),
      to: i2 + pad,
    });
  }, [focusTrade, focusAnchorEpoch, focusPaddingBars, bars]);

  return (
    <div className="relative w-full h-full min-h-[380px]">
      <div ref={containerRef} className="w-full h-full" />

      {/* Minimalist Renk Lejantı (Üst Sol Köşe) */}
      <div className="pointer-events-none absolute top-2 left-2.5 z-10 flex flex-wrap items-center gap-2 rounded-md border border-slate-800/70 bg-[#070b12]/80 px-2.5 py-1 text-[10px] text-slate-300 backdrop-blur-sm">
        {layers.fvg && (
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-xs border border-purple-400/80 bg-purple-500/25" />
            FVG
          </span>
        )}
        {layers.ob && (
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-xs border border-cyan-400/80 bg-cyan-500/25" />
            OB
          </span>
        )}
        {layers.bos && (
          <span className="inline-flex items-center gap-1">
            <span className="h-0.5 w-3 border-t border-dashed border-emerald-400" />
            BOS/CISD
          </span>
        )}
        {layers.liquidity && (
          <span className="inline-flex items-center gap-1">
            <span className="h-0.5 w-3 border-t border-dashed border-purple-400" />
            Likidite
          </span>
        )}
        {setupHighlight &&
          !overlays?.suppress_setup_zone_box &&
          (setupHighlight.zoneTop != null || setupHighlight.sl != null) && (
            <span className="inline-flex items-center gap-1 text-amber-300">
              <span className="h-2.5 w-2.5 rounded-xs border border-amber-400 bg-amber-400/25" />
              Kurulum POI
            </span>
          )}
        {layers.indicators !== false &&
          overlays?.indicator_lines?.map((ln) => (
            <span key={ln.id} className="inline-flex items-center gap-1" style={{ color: ln.color }}>
              <span className="h-0.5 w-3" style={{ backgroundColor: ln.color }} />
              {ln.label}
            </span>
          ))}
        {(selectedTrade ||
          (layers.rrBox !== false && (openPositions.length > 0 || setupHighlight?.tp1 != null))) && (
          <span className="inline-flex items-center gap-1 text-emerald-300">
            <span className="h-2.5 w-2.5 rounded-xs border border-emerald-400 bg-emerald-500/25" />
            TP /
            <span className="h-2.5 w-2.5 rounded-xs border border-rose-400 bg-rose-500/25" />
            SL
          </span>
        )}
        <span className="ml-1 border-l border-slate-700/80 pl-2 font-num text-[10px] text-slate-400">
          {getTimezoneShortLabel(timezone)}
          {sourceLabel ? ` · ${sourceLabel}` : ''}
        </span>
      </div>
    </div>
  );
};
