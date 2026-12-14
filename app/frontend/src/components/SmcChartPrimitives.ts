/**
 * TradingView Lightweight Charts v4 Custom Canvas Primitive:
 * - Yarı saydam dolgulu ve etiketli FVG & Order Block kutuları
 * - Etiketli BOS / CHoCH ve Likidite çizgileri
 * - Canlı Strateji Kurulum Bölgesi (POI) + Risk/Ödül (R:R) Kutusu
 * - Backtest Seçili İşlem Giriş -> Çıkış Yolu + Yeşil TP / Kırmızı SL R:R Kutusu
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

function drawPill(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  bg: string,
  fg: string,
  border?: string,
  align: 'left' | 'right' | 'center' = 'left'
) {
  ctx.save();
  ctx.font = '600 10px "JetBrains Mono", ui-monospace, monospace';
  const metrics = ctx.measureText(text);
  const padX = 5;
  const h = 16;
  const w = metrics.width + padX * 2;
  let drawX = x;
  if (align === 'right') drawX = x - w;
  else if (align === 'center') drawX = x - w / 2;
  const drawY = y - h / 2;

  ctx.fillStyle = bg;
  ctx.beginPath();
  ctx.roundRect(drawX, drawY, w, h, 4);
  ctx.fill();
  if (border) {
    ctx.strokeStyle = border;
    ctx.lineWidth = 1;
    ctx.stroke();
  }
  ctx.fillStyle = fg;
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  ctx.fillText(text, drawX + padX, y + 0.5);
  ctx.restore();
}

class SmcPaneRenderer implements ISeriesPrimitivePaneRenderer {
  constructor(
    private chart: IChartApi,
    private series: ISeriesApi<'Candlestick'>,
    private state: SmcPrimitiveState
  ) {}

  draw(target: { useMediaCoordinateSpace: (cb: (scope: { context: CanvasRenderingContext2D; mediaSize: { width: number; height: number } }) => void) => void }) {
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const ts = this.chart.timeScale();
      const s = this.series;
      const st = this.state;
      const W = mediaSize.width;
      const H = mediaSize.height;

      const barTimes = st.barTimes || [];
      const barCount = barTimes.length;
      const stepSec = Math.max(60, st.barIntervalSec || 900);

      // Herhangi bir saniye hassasiyetli epoch zamanını (örn. otopilot giriş saniyesi) gerçek mum indeksine oturtur
      const logicalAtEpoch = (epochSec: number): number | null => {
        if (barCount === 0 || !Number.isFinite(epochSec)) return null;
        const firstT = barTimes[0];
        const lastT = barTimes[barCount - 1];
        if (epochSec < firstT) {
          const barsBefore = (firstT - epochSec) / stepSec;
          // Yüklü veri penceresinden çok kopuk (ör. farklı yıl/ay CSV) zamanları zorla çizme
          if (barsBefore > 600) return null;
          return Math.max(-20, -barsBefore);
        }
        if (epochSec >= lastT) {
          const barsAfter = (epochSec - lastT) / stepSec;
          // Mevcut canlı mumun içindeki saniyeler (0 <= barsAfter < 1) doğrudan son muma (barCount - 1) oturur
          if (barsAfter < 1) return barCount - 1;
          // Çok ileri tarihli (eski bir CSV incelenirken bugünkü açık işlem) zamanları zorla çizme
          if (barsAfter > 16) return null;
          return barCount - 1 + barsAfter;
        }
        // İkili arama: barTimes[idx] <= epochSec olan en büyük mum indeksi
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
        const c = s.priceToCoordinate(p);
        return c === null ? null : Number(c);
      };

      // Ekran dışına kaydırıldığında ekrana yapışmayan, mumlarla birlikte doğal kayan X aralığı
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

      // Görünür pencereden taşan kutular için güvenli x aralığı
      const clampX = (t1: number, t2: number): [number, number] | null => {
        const x1 = xOf(t1);
        const x2 = xOf(t2);
        if (x1 !== null && x2 !== null) {
          return clampSpanPx(x1, x2, 12);
        }
        if (x1 === null && x2 === null) return null;
        const left = x1 !== null ? x1 : -20;
        const right = x2 !== null ? x2 : W;
        if (right < 0 || left > W) return null;
        return [Math.max(0, left), Math.min(W, Math.max(left + 12, right))];
      };

      ctx.save();

      // 1. STRATEJİ KATMANLARI (Dolgulu FVG, Dolgulu OB, Etiketli BOS/CHoCH, Likidite)
      const dashFor = (style?: 'solid' | 'dashed' | 'dotted', fallback: number[] = []): number[] => {
        if (style === 'solid') return [];
        if (style === 'dashed') return [4, 3];
        if (style === 'dotted') return [2, 3];
        return fallback;
      };

      if (st.overlays) {
        // 1A. FVG Kutuları (önce context, sonra primary çizilir)
        if (st.layers.fvg) {
          const orderedFvgs = [...st.overlays.fvgs.slice(-10)].sort((a, b) =>
            a.role === 'primary' ? 1 : b.role === 'primary' ? -1 : 0
          );
          for (const f of orderedFvgs) {
            const xr = clampX(f.start_time, f.end_time);
            const yTop = yOf(f.top);
            const yBot = yOf(f.bottom);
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
                    ? 'rgba(168, 85, 247, 0.22)'
                    : 'rgba(217, 70, 239, 0.22)'
                  : isContext
                    ? isBull
                      ? 'rgba(168, 85, 247, 0.08)'
                      : 'rgba(217, 70, 239, 0.08)'
                    : isBull
                      ? 'rgba(168, 85, 247, 0.14)'
                      : 'rgba(217, 70, 239, 0.14)');
            ctx.strokeStyle =
              f.border_color ??
              (f.mitigated
                ? 'rgba(168, 85, 247, 0.22)'
                : isPrimary
                  ? isBull
                    ? 'rgba(192, 132, 252, 0.95)'
                    : 'rgba(232, 121, 249, 0.95)'
                  : isContext
                    ? 'rgba(168, 85, 247, 0.4)'
                    : isBull
                      ? 'rgba(168, 85, 247, 0.65)'
                      : 'rgba(217, 70, 239, 0.65)');
            ctx.lineWidth = f.line_width ?? (isPrimary ? 1.6 : 1);
            ctx.setLineDash(dashFor(f.line_style, f.mitigated ? [2, 3] : isPrimary ? [] : [4, 3]));
            ctx.fillRect(x1, top, x2 - x1, height);
            ctx.strokeRect(x1, top, x2 - x1, height);
            ctx.setLineDash([]);

            if (!f.mitigated && x2 - x1 > 28) {
              if (isPrimary) {
                drawPill(
                  ctx,
                  f.label,
                  x2 - 4,
                  top + Math.min(10, height / 2),
                  'rgba(15, 23, 42, 0.9)',
                  '#e9d5ff',
                  'rgba(192, 132, 252, 0.85)',
                  'right'
                );
              } else {
                ctx.font = '600 9px "JetBrains Mono", monospace';
                ctx.fillStyle = isContext ? 'rgba(216, 180, 254, 0.55)' : 'rgba(216, 180, 254, 0.85)';
                ctx.fillText(f.label, x1 + 4, top + Math.min(11, height / 2 + 3));
              }
            }
          }
        }

        // 1B. Order Block Kutuları (önce context, sonra primary çizilir)
        if (st.layers.ob) {
          const orderedObs = [...st.overlays.obs.slice(-8)].sort((a, b) =>
            a.role === 'primary' ? 1 : b.role === 'primary' ? -1 : 0
          );
          for (const ob of orderedObs) {
            const xr = clampX(ob.start_time, ob.end_time);
            const yTop = yOf(ob.top);
            const yBot = yOf(ob.bottom);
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
                    ? 'rgba(6, 182, 212, 0.24)'
                    : 'rgba(249, 115, 22, 0.24)'
                  : isContext
                    ? isBull
                      ? 'rgba(6, 182, 212, 0.08)'
                      : 'rgba(249, 115, 22, 0.08)'
                    : isBull
                      ? 'rgba(6, 182, 212, 0.16)'
                      : 'rgba(249, 115, 22, 0.16)');
            ctx.strokeStyle =
              ob.border_color ??
              (ob.mitigated
                ? 'rgba(100, 116, 139, 0.25)'
                : isPrimary
                  ? isBull
                    ? 'rgba(34, 211, 238, 0.95)'
                    : 'rgba(251, 146, 60, 0.95)'
                  : isContext
                    ? isBull
                      ? 'rgba(6, 182, 212, 0.42)'
                      : 'rgba(249, 115, 22, 0.42)'
                    : isBull
                      ? 'rgba(6, 182, 212, 0.8)'
                      : 'rgba(249, 115, 22, 0.8)');
            ctx.lineWidth = ob.line_width ?? (isPrimary ? 1.7 : ob.mitigated ? 1 : 1.15);
            ctx.setLineDash(dashFor(ob.line_style, isPrimary ? [] : isContext ? [4, 3] : []));
            ctx.fillRect(x1, top, x2 - x1, height);
            ctx.strokeRect(x1, top, x2 - x1, height);
            ctx.setLineDash([]);

            if (!ob.mitigated && x2 - x1 > 28) {
              if (isPrimary) {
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
                drawPill(
                  ctx,
                  ob.label,
                  x2 - 4,
                  top + Math.min(10, height / 2),
                  'rgba(15, 23, 42, 0.9)',
                  pillText,
                  pillBorder,
                  'right'
                );
              } else {
                ctx.font = '600 9px "JetBrains Mono", monospace';
                ctx.fillStyle = isContext
                  ? isBull
                    ? 'rgba(103, 232, 249, 0.55)'
                    : 'rgba(253, 186, 116, 0.55)'
                  : isBull
                    ? 'rgba(103, 232, 249, 0.9)'
                    : 'rgba(253, 186, 116, 0.9)';
                ctx.fillText(ob.label, x1 + 4, top + Math.min(11, height / 2 + 3));
              }
            }
          }
        }

        // 1C. BOS & CHoCH Kırılım Çizgileri
        if (st.layers.bos) {
          const orderedBos = [...st.overlays.bos_choch.slice(-10)].sort((a, b) =>
            a.role === 'primary' ? 1 : b.role === 'primary' ? -1 : 0
          );
          for (const bc of orderedBos) {
            const xr = clampX(bc.start_time, bc.end_time);
            const y = yOf(bc.price);
            if (!xr || y === null || y < 0 || y > H) continue;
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
            if (isContext) ctx.globalAlpha = 0.52;
            ctx.strokeStyle = baseColor;
            ctx.lineWidth = bc.line_width ?? (isPrimary ? 1.8 : 1.1);
            ctx.setLineDash(dashFor(bc.line_style, isPrimary ? [] : [4, 3]));
            ctx.beginPath();
            ctx.moveTo(x1, y);
            ctx.lineTo(x2, y);
            ctx.stroke();
            ctx.setLineDash([]);

            if (x2 - x1 > 24) {
              const midX = (x1 + x2) / 2;
              drawPill(
                ctx,
                bc.label,
                midX,
                y - 9,
                isPrimary ? 'rgba(15, 23, 42, 0.94)' : 'rgba(10, 15, 26, 0.82)',
                baseColor,
                baseColor,
                'center'
              );
            }
            ctx.restore();
          }
        }

        // 1D. Likidite & Sweep Seviyeleri
        if (st.layers.liquidity) {
          const orderedLiq = [...st.overlays.liquidity.slice(-8)].sort((a, b) =>
            a.role === 'primary' ? 1 : b.role === 'primary' ? -1 : 0
          );
          for (const lq of orderedLiq) {
            const xr = clampX(lq.start_time, lq.end_time);
            const y = yOf(lq.price);
            if (!xr || y === null || y < 0 || y > H) continue;
            const [x1, x2] = xr;
            const isPrimary = lq.role === 'primary';
            const isContext = lq.role === 'context';
            const color =
              lq.color ??
              (isPrimary
                ? '#fbbf24'
                : lq.swept
                  ? 'rgba(250, 204, 21, 0.45)'
                  : 'rgba(250, 204, 21, 0.82)');

            ctx.save();
            if (isContext && !lq.color) ctx.globalAlpha = 0.6;
            ctx.strokeStyle = color;
            ctx.lineWidth = lq.line_width ?? (isPrimary ? 1.5 : 1);
            ctx.setLineDash(dashFor(lq.line_style, isPrimary ? [5, 3] : [2, 3]));
            ctx.beginPath();
            ctx.moveTo(x1, y);
            ctx.lineTo(x2, y);
            ctx.stroke();
            ctx.setLineDash([]);

            if (x2 - x1 > 20) {
              if (isPrimary) {
                drawPill(ctx, lq.label, x2, y - 9, 'rgba(15, 23, 42, 0.92)', color, color, 'right');
              } else {
                ctx.font = '600 9px "JetBrains Mono", monospace';
                ctx.fillStyle = color;
                ctx.textAlign = 'right';
                ctx.fillText(lq.label, x2 - 2, y - 4);
              }
            }
            ctx.restore();
          }
        }
      }

      // 2. CANLI STRATEJİ KURULUMU (POI Bölgesi + R:R Kutusu — mum zamanına bağlı, ekrana yapışmaz!)
      const showRRBoxes = st.layers.rrBox !== false;
      const hasMatchingOpenPosition =
        st.openPositions.length > 0 &&
        st.setup != null &&
        st.openPositions.some(
          (pos) =>
            (st.strategyId && pos.strategy_id === st.strategyId) ||
            (st.setup?.direction !== 'NONE' && pos.direction === st.setup?.direction)
        );

      if (st.setup && barCount > 0) {
        const lastIdx = barCount - 1;

        // Primary OB veya FVG başlangıç mumunu bul (varsa kutuyu oradan başlat)
        let primaryStartIdx = Math.max(0, lastIdx - 3);
        const primOb = st.overlays?.obs?.find((o) => o.role === 'primary');
        const primFvg = st.overlays?.fvgs?.find((f) => f.role === 'primary');
        const zoneStartEpoch = primOb?.start_time ?? primFvg?.start_time ?? null;
        if (zoneStartEpoch != null) {
          const zIdx = logicalAtEpoch(zoneStartEpoch);
          if (zIdx !== null) {
            primaryStartIdx = Math.max(Math.max(0, lastIdx - 16), Math.floor(zIdx));
          }
        }

        // 2A. Stratejinin beklediği/kullandığı Kurulum Bölgesi (POI)
        // Strateji kendi primary FVG/OB kutusunu çiziyorsa (suppress_setup_zone_box) ikinci kutuyu bindirme
        if (
          !st.overlays?.suppress_setup_zone_box &&
          st.setup.zoneTop != null &&
          st.setup.zoneBottom != null
        ) {
          const poiSpan = clampSpanPx(
            xOfLogical(Math.max(0, lastIdx - 16)),
            xOfLogical(lastIdx + 6),
            24
          );
          const yT = yOf(st.setup.zoneTop);
          const yB = yOf(st.setup.zoneBottom);
          if (poiSpan && yT !== null && yB !== null) {
            const [leftEdge, rightEdge] = poiSpan;
            const top = Math.min(yT, yB);
            const h = Math.max(4, Math.abs(yB - yT));
            const isWait = st.setup.direction === 'NONE';
            const stroke = isWait ? '#fbbf24' : '#38bdf8';
            const fill = isWait ? 'rgba(251, 191, 36, 0.16)' : 'rgba(56, 189, 248, 0.18)';

            ctx.fillStyle = fill;
            ctx.strokeStyle = stroke;
            ctx.lineWidth = 1.6;
            ctx.setLineDash(isWait ? [6, 3] : []);
            ctx.fillRect(leftEdge, top, rightEdge - leftEdge, h);
            ctx.strokeRect(leftEdge, top, rightEdge - leftEdge, h);
            ctx.setLineDash([]);

            drawPill(
              ctx,
              isWait ? 'KURULUM BÖLGESİ (RETEST BEKLENİYOR)' : `AKTİF KURULUM POI (${st.setup.direction})`,
              rightEdge - 4,
              top - 10,
              'rgba(15, 23, 42, 0.94)',
              stroke,
              stroke,
              'right'
            );
          }
        }

        // 2B. Stratejinin R:R Kutusu (Aynı kurulumdan zaten açık pozisyon varsa çift kutu çizme!)
        if (
          showRRBoxes &&
          !hasMatchingOpenPosition &&
          st.setup.entry != null &&
          st.setup.sl != null &&
          st.setup.tp1 != null
        ) {
          const rrSpan = clampSpanPx(
            xOfLogical(primaryStartIdx),
            xOfLogical(lastIdx + 6),
            24
          );
          if (rrSpan) {
            this._drawRRBox(
              ctx,
              rrSpan[0],
              rrSpan[1],
              st.setup.entry,
              st.setup.sl,
              st.setup.tp1,
              st.setup.direction === 'SELL' ? 'SELL' : 'BUY',
              st.digits,
              yOf,
              'KURULUM'
            );
          }
        }
      }

      // 3. AÇIK PAPER POZİSYONLAR (Giriş mumuna mıhlanmış, zoom/scroll ile doğal hareket eden R:R Kutusu)
      if (showRRBoxes && st.openPositions.length > 0 && barCount > 0) {
        const lastIdx = barCount - 1;
        for (const pos of st.openPositions) {
          const entryEpoch = Math.floor(new Date(pos.entry_time).getTime() / 1000);
          const entryLogical = logicalAtEpoch(entryEpoch);
          if (entryLogical === null) continue;
          const endLogical = Math.max(Math.floor(entryLogical) + 4, lastIdx + 5);
          const posSpan = clampSpanPx(
            xOfLogical(Math.floor(entryLogical)),
            xOfLogical(endLogical),
            24
          );
          if (!posSpan) continue;
          this._drawRRBox(
            ctx,
            posSpan[0],
            posSpan[1],
            pos.entry_price,
            pos.stop_loss,
            pos.take_profit,
            pos.direction === 'SELL' ? 'SELL' : 'BUY',
            st.digits,
            yOf,
            `AÇIK #${pos.id}`
          );
        }
      }

      // 4. BACKTEST: TÜM İŞLEMLER (hafif yol çizgisi) + SEÇİLİ İŞLEM (Tam TradingView R:R Kutusu!)
      if (st.showAllTrades && st.allTrades.length > 0) {
        for (const tr of st.allTrades) {
          if (st.selectedTrade && tr.id === st.selectedTrade.id) continue;
          const x1 = xOf(tr.entry_time);
          const x2 = xOf(tr.exit_time);
          const y1 = yOf(tr.entry_price);
          const y2 = yOf(tr.exit_price);
          if (x1 === null || x2 === null || y1 === null || y2 === null) continue;
          if (x2 < 0 || x1 > W) continue;

          const win = tr.pnl >= 0;
          ctx.strokeStyle = win ? 'rgba(16, 185, 129, 0.45)' : 'rgba(244, 63, 94, 0.45)';
          ctx.lineWidth = 1.25;
          ctx.setLineDash([3, 3]);
          ctx.beginPath();
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
          ctx.stroke();
          ctx.setLineDash([]);

          // Küçük giriş/çıkış noktaları
          ctx.fillStyle = tr.direction === 'BUY' ? '#10b981' : '#f43f5e';
          ctx.beginPath();
          ctx.arc(x1, y1, 3, 0, Math.PI * 2);
          ctx.fill();

          ctx.fillStyle = win ? '#22c55e' : '#ef4444';
          ctx.fillRect(x2 - 2.5, y2 - 2.5, 5, 5);
        }
      }

      // 4B. SEÇİLİ İŞLEM (Backtest & Sinyaller Geçmiş İşlem Ortak) — R:R Kutusu + Giriş -> Çıkış Yolu!
      if (showRRBoxes && st.selectedTrade) {
        const tr = st.selectedTrade;
        const x1Raw = xOf(tr.entry_time);
        const x2Raw = xOf(tr.exit_time);
        const yEntry = yOf(tr.entry_price);
        const yExit = yOf(tr.exit_price);

        if ((x1Raw !== null || x2Raw !== null) && yEntry !== null) {
          const x1 = x1Raw !== null ? x1Raw : 0;
          const x2 = x2Raw !== null ? Math.max(x1 + 26, x2Raw) : Math.min(W - 12, x1 + 90);

          // Yeşil TP / Kırmızı SL R:R Kutusu
          this._drawRRBox(
            ctx,
            Math.max(0, x1),
            Math.min(W - 4, x2),
            tr.entry_price,
            tr.stop_loss,
            tr.take_profit,
            tr.direction,
            st.digits,
            yOf,
            `#${tr.id}`
          );

          // Kalın Giriş -> Çıkış Bağlantı Yolu
          if (yExit !== null) {
            const isSignalOnly = tr.lot_size === 0 && tr.pnl === 0 && tr.r_multiple === 0;
            const isWin = tr.pnl >= 0;
            const pathColor = isSignalOnly ? '#94a3b8' : isWin ? '#22c55e' : '#f4435e';

            ctx.strokeStyle = pathColor;
            ctx.lineWidth = 2.4;
            ctx.setLineDash([6, 4]);
            ctx.beginPath();
            ctx.moveTo(x1, yEntry);
            ctx.lineTo(x2Raw ?? x2, yExit);
            ctx.stroke();
            ctx.setLineDash([]);

            // Giriş Dairesi + Rozet
            ctx.fillStyle = '#3b82f6';
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(x1, yEntry, 5, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();

            const entryLabelY = tr.direction === 'BUY' ? yEntry + 16 : yEntry - 16;
            drawPill(
              ctx,
              `GİRİŞ ${tr.direction} @ ${tr.entry_price.toFixed(st.digits)}`,
              x1,
              entryLabelY,
              'rgba(30, 58, 138, 0.95)',
              '#e0f2fe',
              '#60a5fa',
              'center'
            );

            // Çıkış Noktası + Rozet
            const exitX = x2Raw ?? x2;
            ctx.fillStyle = pathColor;
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(exitX, yExit, 5.5, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();

            const pnlSign = tr.pnl >= 0 ? '+' : '';
            const exitLabelY = yExit <= yEntry ? yExit - 18 : yExit + 18;
            const exitText = isSignalOnly
              ? `${tr.exit_reason}`
              : `${tr.exit_reason} ${pnlSign}$${tr.pnl.toFixed(Math.abs(tr.pnl) < 10 ? 2 : 0)} (${pnlSign}${tr.r_multiple}R)`;
            drawPill(
              ctx,
              exitText,
              exitX,
              exitLabelY,
              isSignalOnly
                ? 'rgba(30, 41, 59, 0.95)'
                : isWin
                  ? 'rgba(6, 78, 59, 0.95)'
                  : 'rgba(136, 19, 55, 0.95)',
              isSignalOnly ? '#e2e8f0' : isWin ? '#d1fae5' : '#ffe4e6',
              pathColor,
              exitX > W - 120 ? 'right' : 'center'
            );
          }
        }
      }

      ctx.restore();
    });
  }

  private _drawRRBox(
    ctx: CanvasRenderingContext2D,
    x1: number,
    x2: number,
    entry: number,
    sl: number,
    tp: number,
    direction: 'BUY' | 'SELL',
    digits: number,
    yOf: (p: number) => number | null,
    tag: string
  ) {
    const yEntry = yOf(entry);
    const ySl = yOf(sl);
    const yTp = yOf(tp);
    if (yEntry === null || ySl === null || yTp === null) return;
    const width = Math.max(18, x2 - x1);

    // Kâr (TP) Kutusu — Yeşil
    const tpTop = Math.min(yEntry, yTp);
    const tpH = Math.max(2, Math.abs(yTp - yEntry));
    ctx.fillStyle = 'rgba(16, 185, 129, 0.16)';
    ctx.strokeStyle = 'rgba(16, 185, 129, 0.75)';
    ctx.lineWidth = 1.2;
    ctx.fillRect(x1, tpTop, width, tpH);
    ctx.strokeRect(x1, tpTop, width, tpH);

    // Risk (SL) Kutusu — Kırmızı
    const slTop = Math.min(yEntry, ySl);
    const slH = Math.max(2, Math.abs(ySl - yEntry));
    ctx.fillStyle = 'rgba(244, 63, 94, 0.16)';
    ctx.strokeStyle = 'rgba(244, 63, 94, 0.75)';
    ctx.lineWidth = 1.2;
    ctx.fillRect(x1, slTop, width, slH);
    ctx.strokeRect(x1, slTop, width, slH);

    // Giriş Çizgisi — Parlak Mavi
    ctx.strokeStyle = '#60a5fa';
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(x1, yEntry);
    ctx.lineTo(x1 + width, yEntry);
    ctx.stroke();

    // R:R hesapla ve TP/SL kenarlarına net etiket yaz
    const risk = Math.abs(entry - sl);
    const reward = Math.abs(tp - entry);
    const rr = risk > 0 ? (reward / risk).toFixed(1) : '2.0';

    drawPill(
      ctx,
      `TP ${tp.toFixed(digits)} (+${rr}R)`,
      x1 + 4,
      yTp + (direction === 'BUY' ? -10 : 10),
      'rgba(6, 78, 59, 0.9)',
      '#6ee7b7',
      '#10b981',
      'left'
    );
    drawPill(
      ctx,
      `SL ${sl.toFixed(digits)} (-1R)`,
      x1 + 4,
      ySl + (direction === 'BUY' ? 10 : -10),
      'rgba(136, 19, 55, 0.9)',
      '#fda4af',
      '#f43f5e',
      'left'
    );
    if (tag && width > 55) {
      ctx.font = '600 9px "JetBrains Mono", monospace';
      ctx.fillStyle = 'rgba(191, 219, 254, 0.9)';
      ctx.fillText(`${tag} ${direction}`, x1 + 4, yEntry - 4);
    }
  }
}

class SmcPaneView implements ISeriesPrimitivePaneView {
  constructor(private parent: SmcVisualPrimitive) {}

  zOrder(): 'top' | 'bottom' | 'normal' {
    return 'normal';
  }

  renderer(): ISeriesPrimitivePaneRenderer | null {
    return this.parent.createRenderer();
  }
}

export class SmcVisualPrimitive implements ISeriesPrimitive<Time> {
  private _chart: IChartApi | null = null;
  private _series: ISeriesApi<'Candlestick'> | null = null;
  private _requestUpdate: (() => void) | null = null;
  private _paneView: SmcPaneView;
  private _state: SmcPrimitiveState;

  constructor(initial: SmcPrimitiveState) {
    this._state = initial;
    this._paneView = new SmcPaneView(this);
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
    return [this._paneView];
  }

  createRenderer(): ISeriesPrimitivePaneRenderer | null {
    if (!this._chart || !this._series) return null;
    return new SmcPaneRenderer(this._chart, this._series, this._state);
  }
}
