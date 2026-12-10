import React, { useEffect, useRef } from 'react';
import { ColorType, createChart, type TickMarkType, type Time } from 'lightweight-charts';
import type { BacktestStrategyResult } from '../types';
import {
  formatChartCrosshairTime,
  formatChartTickMark,
  type ChartTimezoneId,
} from '../utils/timezone';

const PALETTE = ['#3b82f6', '#10b981', '#a855f7', '#f59e0b', '#06b6d4', '#f43f5e'];

interface Props {
  results: BacktestStrategyResult[];
  height?: number;
  timezone?: ChartTimezoneId;
}

export const EquityChart: React.FC<Props> = ({ results, height = 240, timezone = 'Europe/Istanbul' }) => {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || results.length === 0) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: '#0a0f1a' },
        textColor: '#94a3b8',
        fontFamily: 'JetBrains Mono, ui-monospace, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(30, 41, 59, 0.3)' },
        horzLines: { color: 'rgba(30, 41, 59, 0.3)' },
      },
      rightPriceScale: { borderColor: 'rgba(30, 41, 59, 0.8)' },
      localization: {
        locale: 'tr-TR',
        timeFormatter: (time: Time) => formatChartCrosshairTime(time, timezone),
      },
      timeScale: {
        borderColor: 'rgba(30, 41, 59, 0.8)',
        timeVisible: true,
        tickMarkFormatter: (time: Time, tickMarkType: TickMarkType) =>
          formatChartTickMark(time, tickMarkType, timezone),
      },
      width: el.clientWidth || 500,
      height,
    });

    results.forEach((r, idx) => {
      const line = chart.addLineSeries({
        color: PALETTE[idx % PALETTE.length],
        lineWidth: 2,
        title: r.strategy_name,
      });
      const dedup = new Map<number, number>();
      for (const pt of r.equity_curve) {
        dedup.set(pt.time, pt.equity);
      }
      const data = Array.from(dedup.entries())
        .sort((a, b) => a[0] - b[0])
        .map(([time, value]) => ({ time: time as Time, value }));
      line.setData(data);
    });

    chart.timeScale().fitContent();

    const ro = new ResizeObserver(() => {
      if (el.clientWidth > 0) {
        chart.applyOptions({ width: el.clientWidth, height });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
    };
  }, [results, height, timezone]);

  return (
    <div>
      <div className="flex flex-wrap gap-3 mb-2">
        {results.map((r, idx) => (
          <span key={r.strategy_id} className="inline-flex items-center gap-1.5 text-xs text-slate-300">
            <span
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: PALETTE[idx % PALETTE.length] }}
            />
            {r.strategy_name}
          </span>
        ))}
      </div>
      <div ref={ref} className="w-full rounded-lg overflow-hidden border border-slate-800/80" />
    </div>
  );
};
