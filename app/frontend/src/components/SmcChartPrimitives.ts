/**
 * TradingView Lightweight Charts v4 Custom Canvas Primitive:
 * - İki katmanlı Z-Order:
 *   1) 'bottom' (mumların arkası): Yarı saydam FVG, OB, POI ve R:R kutu dolguları (mumlar asla kapanmaz)
 *   2) 'top' (ön plan): BOS/CHoCH, Likidite çizgileri, işlem yolları ve LabelPlacer ile çakışmasız etiketler
 * - 3 kademeli yoğunluk modu ('focus' | 'balanced' | 'all') + zoom LOD + Sadece Mumlar modu
 */

import type {
  IChartApi,
  ISeriesApi,
  ISeriesPrimitive,
  ISeriesPrimitivePaneRenderer,
  ISeriesPrimitivePaneView,
  Logical,
  SeriesAttachedParameter,
  Time,
} from 'lightweight-charts';
import type { BacktestTrade, SmcOverlays, TradeItem } from '../types';
import { LabelPlacer, type ChartDensityMode } from './SmcLabelPlacer';

export type { ChartDensityMode } from './SmcLabelPlacer';

export interface SetupHighlight {
  direction: 'BUY' | 'SELL' | 'NONE';
  stageCode: string;
  zoneTop?: number | null;
  zoneBottom?: number | null;
  entry?: number | null;
  sl?: number | null;
  tp1?: number | null;
  label?: string;
}

export interface PrimitiveLayers {
  fvg: boolean;
  ob: boolean;
  bos: boolean;
  liquidity: boolean;
  rrBox?: boolean;
}

export interface SmcPrimitiveState {
  strategyId?: string | null;
  overlays: SmcOverlays | null;
  layers: PrimitiveLayers;
  density?: ChartDensityMode;
  cleanChart?: boolean;
  setup: SetupHighlight | null;
  openPositions: TradeItem[];
  selectedTrade: BacktestTrade | null;
  allTrades: BacktestTrade[];
  showAllTrades: boolean;
  digits: number;
  barTimes: number[];
  lastBarTime: number | null;
  barIntervalSec: number;
}

interface FilterableItem {
  role?: string;
  mitigated?: boolean;
  swept?: boolean;
}

function selectByDensity<T extends FilterableItem>(
  items: T[] | undefined,
  density: ChartDensityMode,
  opts: { allLimit: number; balancedLimit: number; focusFallbackLimit: number }
): T[] {
  if (!items || items.length === 0) return [];
  if (density === 'all') {
    return [...items.slice(-opts.allLimit)].sort((a, b) =>
      a.role === 'primary' ? 1 : b.role === 'primary' ? -1 : 0
    );
  }
  const primaries = items.filter((x) => x.role === 'primary');
  const activeRest = items.filter(
    (x) => x.role !== 'primary' && !x.mitigated && !x.swept
  );
  if (density === 'focus') {
    if (primaries.length > 0) return primaries;
    return activeRest.slice(-opts.focusFallbackLimit);
  }
  // balanced: tüm primary + en güncel birkaç kırılmamış context
  return [...activeRest.slice(-opts.balancedLimit), ...primaries];
}

function dashFor(style?: 'solid' | 'dashed' | 'dotted', fallback: number[] = []): number[] {
  if (style === 'solid') return [];
  if (style === 'dashed') return [4, 3];
  if (style === 'dotted') return [2, 3];
  return fallback;
}

interface CoordHelpers {
  W: number;
  H: number;
  barCount: number;
  visibleBars: number;
  zoomedOut: boolean;
  logicalAtEpoch: (epochSec: number) => number | null;
  xOfLogical: (logicalIdx: number) => number | null;
  xOf: (t: number) => number | null;
  yOf: (p: number) => number | null;
  clampSpanPx: (x1Raw: number | null, x2Raw: number | null, minWidthPx?: number) => [number, number] | null;
  clampX: (t1: number, t2: number) => [number, number] | null;
}

function buildCoords(
  chart: IChartApi,
  series: ISeriesApi<'Candlestick'>,
  st: SmcPrimitiveState,
  W: number,
  H: number
): CoordHelpers {
  const ts = chart.timeScale();
  const barTimes = st.barTimes || [];
  const barCount = barTimes.length;
  const stepSec = Math.max(60, st.barIntervalSec || 900);
  const visRange = ts.getVisibleLogicalRange();
  const visibleBars = visRange ? Math.max(10, visRange.to - visRange.from) : 100;
  const zoomedOut = visibleBars > 115;

  const logicalAtEpoch = (epochSec: number): number | null => {
    if (barCount === 0 || !Number.isFinite(epochSec)) return null;
    const firstT = barTimes[0];
    const lastT = barTimes[barCount - 1];
    if (epochSec < firstT) {
      const barsBefore = (firstT - epochSec) / stepSec;
      if (barsBefore > 600) return null;
      return Math.max(-20, -barsBefore);
    }
    if (epochSec >= lastT) {
      const barsAfter = (epochSec - lastT) / stepSec;
      if (barsAfter < 1) return barCount - 1;
      if (barsAfter > 16) return null;
      return barCount - 1 + barsAfter;
    }
    let lo = 0;
    let hi = barCount - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (barTimes[mid] <= epochSec) lo = mid;
      else hi = mid - 1;
    }
    return lo;
  };

  const xOfLogical = (logicalIdx: number): number | null => {
    const c = ts.logicalToCoordinate(logicalIdx as Logical);
    return c === null ? null : Number(c);
  };

  const xOf = (t: number): number | null => {
    const direct = ts.timeToCoordinate(t as Time);
    if (direct !== null) return Number(direct);
    const lIdx = logicalAtEpoch(t);
    return lIdx !== null ? xOfLogical(lIdx) : null;
  };

  const yOf = (p: number): number | null => {
    const c = series.priceToCoordinate(p);
    return c === null ? null : Number(c);
  };

  const clampSpanPx = (
    x1Raw: number | null,
    x2Raw: number | null,
    minWidthPx = 18
  ): [number, number] | null => {
    if (x1Raw === null || x2Raw === null) return null;
    const left = Math.min(x1Raw, x2Raw);
    const right = Math.max(x1Raw, x2Raw);
    if (right < 0 || left > W) return null;
    const clampedLeft = Math.max(0, left);
    const clampedRight = Math.min(W - 4, Math.max(clampedLeft + minWidthPx, right));
    if (clampedRight <= clampedLeft) return null;
    return [clampedLeft, clampedRight];
  };

  const clampX = (t1: number, t2: number): [number, number] | null => {
    const x1 = xOf(t1);
    const x2 = xOf(t2);
    if (x1 !== null && x2 !== null) return clampSpanPx(x1, x2, 12);
    if (x1 === null && x2 === null) return null;
    const left = x1 !== null ? x1 : -20;
    const right = x2 !== null ? x2 : W;
    if (right < 0 || left > W) return null;
    return [Math.max(0, left), Math.min(W, Math.max(left + 12, right))];
  };

  return { W, H, barCount, visibleBars, zoomedOut, logicalAtEpoch, xOfLogical, xOf, yOf, clampSpanPx, clampX };
}

function resolvePrimaryStartIdx(st: SmcPrimitiveState, c: CoordHelpers): number {
  const lastIdx = c.barCount - 1;
  let primaryStartIdx = Math.max(0, lastIdx - 3);
  const primOb = st.overlays?.obs?.find((o) => o.role === 'primary');
  const primFvg = st.overlays?.fvgs?.find((f) => f.role === 'primary');
  const zoneStartEpoch = primOb?.start_time ?? primFvg?.start_time ?? null;
  if (zoneStartEpoch != null) {
    const zIdx = c.logicalAtEpoch(zoneStartEpoch);
    if (zIdx !== null) {
      primaryStartIdx = Math.max(Math.max(0, lastIdx - 16), Math.floor(zIdx));
    }
  }
  return primaryStartIdx;
}

function hasOpenMatch(st: SmcPrimitiveState): boolean {
  return (
    st.openPositions.length > 0 &&
    st.setup != null &&
    st.openPositions.some(
      (pos) =>
        (st.strategyId && pos.strategy_id === st.strategyId) ||
        (st.setup?.direction !== 'NONE' && pos.direction === st.setup?.direction)
    )
  );
}

class SmcPaneRenderer implements ISeriesPrimitivePaneRenderer {
  constructor(
    private chart: IChartApi,
    private series: ISeriesApi<'Candlestick'>,
    private state: SmcPrimitiveState,
    private pass: 'zones' | 'foreground'
  ) {}

  draw(target: {
    useMediaCoordinateSpace: (
      cb: (scope: { context: CanvasRenderingContext2D; mediaSize: { width: number; height: number } }) => void
    ) => void;
  }) {
    if (this.state.cleanChart) return;
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const st = this.state;
      const density: ChartDensityMode = st.density ?? 'balanced';
      const c = buildCoords(this.chart, this.series, st, mediaSize.width, mediaSize.height);
      ctx.save();
      if (this.pass === 'zones') {
        this._drawZonesPass(ctx, st, density, c);
      } else {
        this._drawForegroundPass(ctx, st, density, c);
      }
      ctx.restore();
    });
  }

  /** Mumların ARKASINA çizilen yarı saydam kutular (FVG, OB, POI, R:R dolguları). */
  private _drawZonesPass(
    ctx: CanvasRenderingContext2D,
    st: SmcPrimitiveState,
    density: ChartDensityMode,
    c: CoordHelpers
  ) {
    const isBalanced = density === 'balanced';

    if (st.overlays) {
      // 1A. FVG Kutuları
      if (st.layers.fvg) {
        const fvgs = selectByDensity(st.overlays.fvgs, density, {
          allLimit: 10,
          balancedLimit: 3,
          focusFallbackLimit: 2,
        });
        for (const f of fvgs) {
          const xr = c.clampX(f.start_time, f.end_time);
          const yTop = c.yOf(f.top);
          const yBot = c.yOf(f.bottom);
          if (!xr || yTop === null || yBot === null) continue;
          const [x1, x2] = xr;
          const top = Math.min(yTop, yBot);
          const height = Math.max(2, Math.abs(yBot - yTop));
          const isBull = f.direction === 'bullish';
          const isPrimary = f.role === 'primary';
          const isContext = f.role === 'context';

          ctx.fillStyle =
            f.fill_color ??
            (f.mitigated
              ? 'rgba(168, 85, 247, 0.04)'
              : isPrimary
                ? isBull
                  ? 'rgba(168, 85, 247, 0.20)'
                  : 'rgba(217, 70, 239, 0.20)'
                : isContext || isBalanced
                  ? isBull
                    ? 'rgba(168, 85, 247, 0.06)'
                    : 'rgba(217, 70, 239, 0.06)'
                  : isBull
                    ? 'rgba(168, 85, 247, 0.12)'
                    : 'rgba(217, 70, 239, 0.12)');
          ctx.strokeStyle =
            f.border_color ??
            (f.mitigated
              ? 'rgba(168, 85, 247, 0.20)'
              : isPrimary
                ? isBull
                  ? 'rgba(192, 132, 252, 0.90)'
                  : 'rgba(232, 121, 249, 0.90)'
                : isContext || isBalanced
                  ? 'rgba(168, 85, 247, 0.32)'
                  : isBull
                    ? 'rgba(168, 85, 247, 0.58)'
                    : 'rgba(217, 70, 239, 0.58)');
          ctx.lineWidth = f.line_width ?? (isPrimary ? 1.5 : 1);
          ctx.setLineDash(dashFor(f.line_style, f.mitigated ? [2, 3] : isPrimary ? [] : [4, 3]));
          ctx.fillRect(x1, top, x2 - x1, height);
          ctx.strokeRect(x1, top, x2 - x1, height);
          ctx.setLineDash([]);
        }
      }

      // 1B. Order Block Kutuları
      if (st.layers.ob) {
        const obs = selectByDensity(st.overlays.obs, density, {
          allLimit: 8,
          balancedLimit: 3,
          focusFallbackLimit: 2,
        });
        for (const ob of obs) {
          const xr = c.clampX(ob.start_time, ob.end_time);
          const yTop = c.yOf(ob.top);
          const yBot = c.yOf(ob.bottom);
          if (!xr || yTop === null || yBot === null) continue;
          const [x1, x2] = xr;
          const top = Math.min(yTop, yBot);
          const height = Math.max(2, Math.abs(yBot - yTop));
          const isBull = ob.direction === 'bullish';
          const isPrimary = ob.role === 'primary';
          const isContext = ob.role === 'context';

          ctx.fillStyle =
            ob.fill_color ??
            (ob.mitigated
              ? 'rgba(6, 182, 212, 0.04)'
              : isPrimary
                ? isBull
                  ? 'rgba(6, 182, 212, 0.20)'
                  : 'rgba(249, 115, 22, 0.20)'
                : isContext || isBalanced
                  ? isBull
                    ? 'rgba(6, 182, 212, 0.06)'
                    : 'rgba(249, 115, 22, 0.06)'
                  : isBull
                    ? 'rgba(6, 182, 212, 0.14)'
                    : 'rgba(249, 115, 22, 0.14)');
          ctx.strokeStyle =
            ob.border_color ??
            (ob.mitigated
              ? 'rgba(100, 116, 139, 0.22)'
              : isPrimary
                ? isBull
                  ? 'rgba(34, 211, 238, 0.90)'
                  : 'rgba(251, 146, 60, 0.90)'
                : isContext || isBalanced
                  ? isBull
                    ? 'rgba(6, 182, 212, 0.34)'
                    : 'rgba(249, 115, 22, 0.34)'
                  : isBull
                    ? 'rgba(6, 182, 212, 0.72)'
                    : 'rgba(249, 115, 22, 0.72)');
          ctx.lineWidth = ob.line_width ?? (isPrimary ? 1.6 : ob.mitigated ? 1 : 1.1);
          ctx.setLineDash(dashFor(ob.line_style, isPrimary ? [] : isContext ? [4, 3] : []));
          ctx.fillRect(x1, top, x2 - x1, height);
          ctx.strokeRect(x1, top, x2 - x1, height);
          ctx.setLineDash([]);
        }
      }
    }

    // 2. POI & R:R Kutularının Dolguları (mumların arkasında)
    const showRRBoxes = st.layers.rrBox !== false;
    const matchingOpen = hasOpenMatch(st);

    if (st.setup && c.barCount > 0) {
      const lastIdx = c.barCount - 1;
      if (
        !st.overlays?.suppress_setup_zone_box &&
        st.setup.zoneTop != null &&
        st.setup.zoneBottom != null
      ) {
        const poiSpan = c.clampSpanPx(
          c.xOfLogical(Math.max(0, lastIdx - 16)),
          c.xOfLogical(lastIdx + 6),
          24
        );
        const yT = c.yOf(st.setup.zoneTop);
        const yB = c.yOf(st.setup.zoneBottom);
        if (poiSpan && yT !== null && yB !== null) {
          const [leftEdge, rightEdge] = poiSpan;
          const top = Math.min(yT, yB);
          const h = Math.max(4, Math.abs(yB - yT));
          const isWait = st.setup.direction === 'NONE';
          ctx.fillStyle = isWait ? 'rgba(251, 191, 36, 0.14)' : 'rgba(56, 189, 248, 0.16)';
          ctx.strokeStyle = isWait ? '#fbbf24' : '#38bdf8';
          ctx.lineWidth = 1.5;
          ctx.setLineDash(isWait ? [6, 3] : []);
          ctx.fillRect(leftEdge, top, rightEdge - leftEdge, h);
          ctx.strokeRect(leftEdge, top, rightEdge - leftEdge, h);
          ctx.setLineDash([]);
        }
      }

      if (
        showRRBoxes &&
        !matchingOpen &&
        st.setup.entry != null &&
        st.setup.sl != null &&
        st.setup.tp1 != null
      ) {
        const primaryStartIdx = resolvePrimaryStartIdx(st, c);
        const rrSpan = c.clampSpanPx(c.xOfLogical(primaryStartIdx), c.xOfLogical(lastIdx + 6), 24);
        if (rrSpan) {
          this._drawRRBoxFill(ctx, rrSpan[0], rrSpan[1], st.setup.entry, st.setup.sl, st.setup.tp1, c.yOf);
        }
      }
    }

    if (showRRBoxes && st.openPositions.length > 0 && c.barCount > 0) {
      const lastIdx = c.barCount - 1;
      for (const pos of st.openPositions) {
        const entryEpoch = Math.floor(new Date(pos.entry_time).getTime() / 1000);
        const entryLogical = c.logicalAtEpoch(entryEpoch);
        if (entryLogical === null) continue;
        const endLogical = Math.max(Math.floor(entryLogical) + 4, lastIdx + 5);
        const posSpan = c.clampSpanPx(c.xOfLogical(Math.floor(entryLogical)), c.xOfLogical(endLogical), 24);
        if (posSpan) {
          this._drawRRBoxFill(ctx, posSpan[0], posSpan[1], pos.entry_price, pos.stop_loss, pos.take_profit, c.yOf);
        }
      }
    }

    if (showRRBoxes && st.selectedTrade) {
      const tr = st.selectedTrade;
      const x1Raw = c.xOf(tr.entry_time);
      const x2Raw = c.xOf(tr.exit_time);
      if (x1Raw !== null || x2Raw !== null) {
        const x1 = x1Raw !== null ? x1Raw : 0;
        const x2 = x2Raw !== null ? Math.max(x1 + 26, x2Raw) : Math.min(c.W - 12, x1 + 90);
        this._drawRRBoxFill(
          ctx,
          Math.max(0, x1),
          Math.min(c.W - 4, x2),
          tr.entry_price,
          tr.stop_loss,
          tr.take_profit,
          c.yOf
        );
      }
    }
  }

  /** Ön plan: yapısal çizgiler, işlem yolları ve LabelPlacer ile çakışmasız etiketler. */
  private _drawForegroundPass(
    ctx: CanvasRenderingContext2D,
    st: SmcPrimitiveState,
    density: ChartDensityMode,
    c: CoordHelpers
  ) {
    const labels = new LabelPlacer();
    const showContextLabels = density === 'all' || (density === 'balanced' && !c.zoomedOut);

    if (st.overlays) {
      // FVG Etiketlerini Kuyruğa Ekle
      if (st.layers.fvg) {
        const fvgs = selectByDensity(st.overlays.fvgs, density, {
          allLimit: 10,
          balancedLimit: 3,
          focusFallbackLimit: 2,
        });
        for (const f of fvgs) {
          if (f.mitigated) continue;
          const xr = c.clampX(f.start_time, f.end_time);
          const yTop = c.yOf(f.top);
          const yBot = c.yOf(f.bottom);
          if (!xr || yTop === null || yBot === null) continue;
          const [x1, x2] = xr;
          const width = x2 - x1;
          const top = Math.min(yTop, yBot);
          const height = Math.abs(yBot - yTop);
          const isPrimary = f.role === 'primary';
          if (isPrimary && width > 26) {
            labels.add({
              priority: 52,
              text: f.label,
              x: x2 - 4,
              y: top + Math.min(10, Math.max(6, height / 2)),
              bg: 'rgba(15, 23, 42, 0.90)',
              fg: '#e9d5ff',
              border: 'rgba(192, 132, 252, 0.85)',
              align: 'right',
              kind: 'pill',
            });
          } else if (!isPrimary && showContextLabels && width > 42 && height >= 9) {
            labels.add({
              priority: 18,
              text: f.label,
              x: x1 + 4,
              y: top + Math.min(10, height / 2),
              fg: 'rgba(216, 180, 254, 0.72)',
              align: 'left',
              kind: 'text',
              optional: true,
            });
          }
        }
      }

      // OB Etiketlerini Kuyruğa Ekle
      if (st.layers.ob) {
        const obs = selectByDensity(st.overlays.obs, density, {
          allLimit: 8,
          balancedLimit: 3,
          focusFallbackLimit: 2,
        });
        for (const ob of obs) {
          if (ob.mitigated) continue;
          const xr = c.clampX(ob.start_time, ob.end_time);
          const yTop = c.yOf(ob.top);
          const yBot = c.yOf(ob.bottom);
          if (!xr || yTop === null || yBot === null) continue;
          const [x1, x2] = xr;
          const width = x2 - x1;
          const top = Math.min(yTop, yBot);
          const height = Math.abs(yBot - yTop);
          const isBull = ob.direction === 'bullish';
          const isPrimary = ob.role === 'primary';

          if (isPrimary && width > 26) {
            const pillBorder =
              ob.border_color ??
              (isBull ? 'rgba(34, 211, 238, 0.85)' : 'rgba(251, 146, 60, 0.85)');
            const pillText = ob.border_color
              ? isBull
                ? '#86efac'
                : '#fda4af'
              : isBull
                ? '#67e8f9'
                : '#fdba74';
            labels.add({
              priority: 54,
              text: ob.label,
              x: x2 - 4,
              y: top + Math.min(10, Math.max(6, height / 2)),
              bg: 'rgba(15, 23, 42, 0.90)',
              fg: pillText,
              border: pillBorder,
              align: 'right',
              kind: 'pill',
            });
          } else if (!isPrimary && showContextLabels && width > 42 && height >= 9) {
            labels.add({
              priority: 19,
              text: ob.label,
              x: x1 + 4,
              y: top + Math.min(10, height / 2),
              fg: isBull ? 'rgba(103, 232, 249, 0.72)' : 'rgba(253, 186, 116, 0.72)',
              align: 'left',
              kind: 'text',
              optional: true,
            });
          }
        }
      }

      // 1C. BOS & CHoCH Kırılım Çizgileri
      if (st.layers.bos) {
        const bosList = selectByDensity(st.overlays.bos_choch, density, {
          allLimit: 10,
          balancedLimit: 4,
          focusFallbackLimit: 2,
        });
        for (const bc of bosList) {
          const xr = c.clampX(bc.start_time, bc.end_time);
          const y = c.yOf(bc.price);
          if (!xr || y === null || y < 0 || y > c.H) continue;
          const [x1, x2] = xr;
          const isPrimary = bc.role === 'primary';
          const isContext = bc.role === 'context';
          const baseColor =
            bc.color ??
            (bc.kind === 'choch'
              ? '#60a5fa'
              : bc.direction === 'bullish'
                ? '#34d399'
                : '#fbbf24');

          ctx.save();
          if (isContext) ctx.globalAlpha = density === 'balanced' ? 0.42 : 0.55;
          ctx.strokeStyle = baseColor;
          ctx.lineWidth = bc.line_width ?? (isPrimary ? 1.8 : 1.05);
          ctx.setLineDash(dashFor(bc.line_style, isPrimary ? [] : [4, 3]));
          ctx.beginPath();
          ctx.moveTo(x1, y);
          ctx.lineTo(x2, y);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.restore();

          if (x2 - x1 > 24 && (isPrimary || showContextLabels)) {
            labels.add({
              priority: isPrimary ? 55 : 22,
              text: bc.label,
              x: (x1 + x2) / 2,
              y: y - 9,
              bg: isPrimary ? 'rgba(15, 23, 42, 0.94)' : 'rgba(10, 15, 26, 0.82)',
              fg: baseColor,
              border: baseColor,
              align: 'center',
              kind: 'pill',
              optional: !isPrimary,
            });
          }
        }
      }

      // 1D. Likidite & Sweep Seviyeleri
      if (st.layers.liquidity) {
        const liqList = selectByDensity(st.overlays.liquidity, density, {
          allLimit: 8,
          balancedLimit: 3,
          focusFallbackLimit: 2,
        });
        for (const lq of liqList) {
          const xr = c.clampX(lq.start_time, lq.end_time);
          const y = c.yOf(lq.price);
          if (!xr || y === null || y < 0 || y > c.H) continue;
          const [x1, x2] = xr;
          const isPrimary = lq.role === 'primary';
          const isContext = lq.role === 'context';
          const color =
            lq.color ??
            (isPrimary
              ? '#fbbf24'
              : lq.swept
                ? 'rgba(250, 204, 21, 0.42)'
                : 'rgba(250, 204, 21, 0.80)');

          ctx.save();
          if (isContext && !lq.color) ctx.globalAlpha = density === 'balanced' ? 0.5 : 0.6;
          ctx.strokeStyle = color;
          ctx.lineWidth = lq.line_width ?? (isPrimary ? 1.5 : 1);
          ctx.setLineDash(dashFor(lq.line_style, isPrimary ? [5, 3] : [2, 3]));
          ctx.beginPath();
          ctx.moveTo(x1, y);
          ctx.lineTo(x2, y);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.restore();

          if (x2 - x1 > 22 && (isPrimary || showContextLabels)) {
            labels.add({
              priority: isPrimary ? 56 : 20,
              text: lq.label,
              x: x2 - 2,
              y: y - 9,
              bg: 'rgba(15, 23, 42, 0.92)',
              fg: color,
              border: isPrimary ? color : undefined,
              align: 'right',
              kind: isPrimary ? 'pill' : 'text',
              optional: !isPrimary,
            });
          }
        }
      }
    }

    // 2. Canlı Kurulum POI Etiketi + R:R Giriş Çizgisi & Etiketleri
    const showRRBoxes = st.layers.rrBox !== false;
    const matchingOpen = hasOpenMatch(st);

    if (st.setup && c.barCount > 0) {
      const lastIdx = c.barCount - 1;
      if (
        !st.overlays?.suppress_setup_zone_box &&
        st.setup.zoneTop != null &&
        st.setup.zoneBottom != null
      ) {
        const poiSpan = c.clampSpanPx(
          c.xOfLogical(Math.max(0, lastIdx - 16)),
          c.xOfLogical(lastIdx + 6),
          24
        );
        const yT = c.yOf(st.setup.zoneTop);
        const yB = c.yOf(st.setup.zoneBottom);
        if (poiSpan && yT !== null && yB !== null) {
          const isWait = st.setup.direction === 'NONE';
          const stroke = isWait ? '#fbbf24' : '#38bdf8';
          labels.add({
            priority: 68,
            text: isWait ? 'POI · RETEST' : `POI (${st.setup.direction})`,
            x: poiSpan[1] - 4,
            y: Math.min(yT, yB) - 10,
            bg: 'rgba(15, 23, 42, 0.94)',
            fg: stroke,
            border: stroke,
            align: 'right',
            kind: 'pill',
          });
        }
      }

      if (
        showRRBoxes &&
        !matchingOpen &&
        st.setup.entry != null &&
        st.setup.sl != null &&
        st.setup.tp1 != null
      ) {
        const primaryStartIdx = resolvePrimaryStartIdx(st, c);
        const rrSpan = c.clampSpanPx(c.xOfLogical(primaryStartIdx), c.xOfLogical(lastIdx + 6), 24);
        if (rrSpan) {
          this._drawRRBoxForeground(
            ctx,
            labels,
            rrSpan[0],
            rrSpan[1],
            st.setup.entry,
            st.setup.sl,
            st.setup.tp1,
            st.setup.direction === 'SELL' ? 'SELL' : 'BUY',
            st.digits,
            c.yOf,
            'KURULUM',
            72
          );
        }
      }
    }

    // 3. Açık Paper Pozisyonlar (Ön Plan Çizgi + Yüksek Öncelikli Etiketler)
    if (showRRBoxes && st.openPositions.length > 0 && c.barCount > 0) {
      const lastIdx = c.barCount - 1;
      for (const pos of st.openPositions) {
        const entryEpoch = Math.floor(new Date(pos.entry_time).getTime() / 1000);
        const entryLogical = c.logicalAtEpoch(entryEpoch);
        if (entryLogical === null) continue;
        const endLogical = Math.max(Math.floor(entryLogical) + 4, lastIdx + 5);
        const posSpan = c.clampSpanPx(c.xOfLogical(Math.floor(entryLogical)), c.xOfLogical(endLogical), 24);
        if (!posSpan) continue;
        this._drawRRBoxForeground(
          ctx,
          labels,
          posSpan[0],
          posSpan[1],
          pos.entry_price,
          pos.stop_loss,
          pos.take_profit,
          pos.direction === 'SELL' ? 'SELL' : 'BUY',
          st.digits,
          c.yOf,
          `AÇIK #${pos.id}`,
          84
        );
      }
    }

    // 4A. Backtest Tüm İşlemler (Odak modunda yalnızca seçili işlem gösterilir)
    if (st.showAllTrades && density !== 'focus' && st.allTrades.length > 0) {
      for (const tr of st.allTrades) {
        if (st.selectedTrade && tr.id === st.selectedTrade.id) continue;
        const x1 = c.xOf(tr.entry_time);
        const x2 = c.xOf(tr.exit_time);
        const y1 = c.yOf(tr.entry_price);
        const y2 = c.yOf(tr.exit_price);
        if (x1 === null || x2 === null || y1 === null || y2 === null) continue;
        if (x2 < 0 || x1 > c.W) continue;

        const win = tr.pnl >= 0;
        ctx.strokeStyle = win ? 'rgba(16, 185, 129, 0.42)' : 'rgba(244, 63, 94, 0.42)';
        ctx.lineWidth = 1.2;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
        ctx.setLineDash([]);

        ctx.fillStyle = tr.direction === 'BUY' ? '#10b981' : '#f43f5e';
        ctx.beginPath();
        ctx.arc(x1, y1, 2.8, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = win ? '#22c55e' : '#ef4444';
        ctx.fillRect(x2 - 2.2, y2 - 2.2, 4.4, 4.4);
      }
    }

    // 4B. Seçili İşlem (En Yüksek Öncelik — 100)
    if (showRRBoxes && st.selectedTrade) {
      const tr = st.selectedTrade;
      const x1Raw = c.xOf(tr.entry_time);
      const x2Raw = c.xOf(tr.exit_time);
      const yEntry = c.yOf(tr.entry_price);
      const yExit = c.yOf(tr.exit_price);

      if ((x1Raw !== null || x2Raw !== null) && yEntry !== null) {
        const x1 = x1Raw !== null ? x1Raw : 0;
        const x2 = x2Raw !== null ? Math.max(x1 + 26, x2Raw) : Math.min(c.W - 12, x1 + 90);

        this._drawRRBoxForeground(
          ctx,
          labels,
          Math.max(0, x1),
          Math.min(c.W - 4, x2),
          tr.entry_price,
          tr.stop_loss,
          tr.take_profit,
          tr.direction,
          st.digits,
          c.yOf,
          `#${tr.id}`,
          92
        );

        if (yExit !== null) {
          const isSignalOnly = tr.lot_size === 0 && tr.pnl === 0 && tr.r_multiple === 0;
          const isWin = tr.pnl >= 0;
          const pathColor = isSignalOnly ? '#94a3b8' : isWin ? '#22c55e' : '#f43f5e';

          ctx.strokeStyle = pathColor;
          ctx.lineWidth = 2.4;
          ctx.setLineDash([6, 4]);
          ctx.beginPath();
          ctx.moveTo(x1, yEntry);
          ctx.lineTo(x2Raw ?? x2, yExit);
          ctx.stroke();
          ctx.setLineDash([]);

          ctx.fillStyle = '#3b82f6';
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(x1, yEntry, 5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();

          labels.add({
            priority: 100,
            text: `GİRİŞ ${tr.direction} @ ${tr.entry_price.toFixed(st.digits)}`,
            x: x1,
            y: tr.direction === 'BUY' ? yEntry + 16 : yEntry - 16,
            bg: 'rgba(30, 58, 138, 0.95)',
            fg: '#e0f2fe',
            border: '#60a5fa',
            align: 'center',
            kind: 'pill',
          });

          const exitX = x2Raw ?? x2;
          ctx.fillStyle = pathColor;
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(exitX, yExit, 5.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();

          const pnlSign = tr.pnl >= 0 ? '+' : '';
          const exitText = isSignalOnly
            ? `${tr.exit_reason}`
            : `${tr.exit_reason} ${pnlSign}$${tr.pnl.toFixed(Math.abs(tr.pnl) < 10 ? 2 : 0)} (${pnlSign}${tr.r_multiple}R)`;
          labels.add({
            priority: 100,
            text: exitText,
            x: exitX,
            y: yExit <= yEntry ? yExit - 18 : yExit + 18,
            bg: isSignalOnly
              ? 'rgba(30, 41, 59, 0.95)'
              : isWin
                ? 'rgba(6, 78, 59, 0.95)'
                : 'rgba(136, 19, 55, 0.95)',
            fg: isSignalOnly ? '#e2e8f0' : isWin ? '#d1fae5' : '#ffe4e6',
            border: pathColor,
            align: exitX > c.W - 120 ? 'right' : 'center',
            kind: 'pill',
          });
        }
      }
    }

    // Tüm etiketleri çakışma kontrolü ile çiz!
    labels.flush(ctx, c.W, c.H);
  }

  private _drawRRBoxFill(
    ctx: CanvasRenderingContext2D,
    x1: number,
    x2: number,
    entry: number,
    sl: number,
    tp: number,
    yOf: (p: number) => number | null
  ) {
    const yEntry = yOf(entry);
    const ySl = yOf(sl);
    const yTp = yOf(tp);
    if (yEntry === null || ySl === null || yTp === null) return;
    const width = Math.max(18, x2 - x1);

    const tpTop = Math.min(yEntry, yTp);
    const tpH = Math.max(2, Math.abs(yTp - yEntry));
    ctx.fillStyle = 'rgba(16, 185, 129, 0.14)';
    ctx.strokeStyle = 'rgba(16, 185, 129, 0.65)';
    ctx.lineWidth = 1.15;
    ctx.fillRect(x1, tpTop, width, tpH);
    ctx.strokeRect(x1, tpTop, width, tpH);

    const slTop = Math.min(yEntry, ySl);
    const slH = Math.max(2, Math.abs(ySl - yEntry));
    ctx.fillStyle = 'rgba(244, 63, 94, 0.14)';
    ctx.strokeStyle = 'rgba(244, 63, 94, 0.65)';
    ctx.lineWidth = 1.15;
    ctx.fillRect(x1, slTop, width, slH);
    ctx.strokeRect(x1, slTop, width, slH);
  }

  private _drawRRBoxForeground(
    ctx: CanvasRenderingContext2D,
    labels: LabelPlacer,
    x1: number,
    x2: number,
    entry: number,
    sl: number,
    tp: number,
    direction: 'BUY' | 'SELL',
    digits: number,
    yOf: (p: number) => number | null,
    tag: string,
    priority: number
  ) {
    const yEntry = yOf(entry);
    const ySl = yOf(sl);
    const yTp = yOf(tp);
    if (yEntry === null || ySl === null || yTp === null) return;
    const width = Math.max(18, x2 - x1);

    ctx.strokeStyle = '#60a5fa';
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(x1, yEntry);
    ctx.lineTo(x1 + width, yEntry);
    ctx.stroke();

    const risk = Math.abs(entry - sl);
    const reward = Math.abs(tp - entry);
    const rr = risk > 0 ? (reward / risk).toFixed(1) : '2.0';

    labels.add({
      priority,
      text: `TP ${tp.toFixed(digits)} (+${rr}R)`,
      x: x1 + 4,
      y: yTp + (direction === 'BUY' ? -10 : 10),
      bg: 'rgba(6, 78, 59, 0.92)',
      fg: '#6ee7b7',
      border: '#10b981',
      align: 'left',
      kind: 'pill',
    });
    labels.add({
      priority,
      text: `SL ${sl.toFixed(digits)} (-1R)`,
      x: x1 + 4,
      y: ySl + (direction === 'BUY' ? 10 : -10),
      bg: 'rgba(136, 19, 55, 0.92)',
      fg: '#fda4af',
      border: '#f43f5e',
      align: 'left',
      kind: 'pill',
    });
    if (tag && width > 55) {
      labels.add({
        priority: priority - 5,
        text: `${tag} ${direction}`,
        x: x1 + 4,
        y: yEntry - 8,
        fg: 'rgba(191, 219, 254, 0.92)',
        align: 'left',
        kind: 'text',
        optional: true,
      });
    }
  }
}

class SmcPaneView implements ISeriesPrimitivePaneView {
  constructor(
    private parent: SmcVisualPrimitive,
    private pass: 'zones' | 'foreground'
  ) {}

  zOrder(): 'top' | 'bottom' | 'normal' {
    return this.pass === 'zones' ? 'bottom' : 'top';
  }

  renderer(): ISeriesPrimitivePaneRenderer | null {
    return this.parent.createRenderer(this.pass);
  }
}

export class SmcVisualPrimitive implements ISeriesPrimitive<Time> {
  private _chart: IChartApi | null = null;
  private _series: ISeriesApi<'Candlestick'> | null = null;
  private _requestUpdate: (() => void) | null = null;
  private _zonesView: SmcPaneView;
  private _fgView: SmcPaneView;
  private _state: SmcPrimitiveState;

  constructor(initial: SmcPrimitiveState) {
    this._state = initial;
    this._zonesView = new SmcPaneView(this, 'zones');
    this._fgView = new SmcPaneView(this, 'foreground');
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this._chart = param.chart;
    this._series = param.series as ISeriesApi<'Candlestick'>;
    this._requestUpdate = param.requestUpdate;
    this._requestUpdate();
  }

  detached(): void {
    this._chart = null;
    this._series = null;
    this._requestUpdate = null;
  }

  updateState(next: SmcPrimitiveState): void {
    this._state = next;
    this._requestUpdate?.();
  }

  updateAllViews(): void {
    // Renderer draw anında güncel koordinatları okur
  }

  paneViews(): readonly ISeriesPrimitivePaneView[] {
    return [this._zonesView, this._fgView];
  }

  createRenderer(pass: 'zones' | 'foreground'): ISeriesPrimitivePaneRenderer | null {
    if (!this._chart || !this._series) return null;
    return new SmcPaneRenderer(this._chart, this._series, this._state, pass);
  }
}
