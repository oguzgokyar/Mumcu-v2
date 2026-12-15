/**
 * Ortak Strateji Grafik Paneli (Single Source of Truth — Canlı Kokpit & Backtest).
 *
 * Her iki ekran da bu tek bileşeni kullanır:
 * - Stratejinin kendi `overlays.layers_meta` yönergesine göre dinamik katman aç/kapa çubuğu
 * - Strateji değiştiğinde geçerli katmanları otomatik açma, geçersizleri kapatma
 * - Tam Ekran (Fullscreen API + fixed fallback + Esc) modu
 * - Karar zaman dilimi / strateji varsayılan zaman dilimi uyum göstergesi
 * - ChartCanvas + SmcVisualPrimitive çizim motoru
 */

import React, { useEffect, useRef, useState } from 'react';
import { Eye, EyeOff, Layers, Maximize2, Minimize2 } from 'lucide-react';
import { ChartCanvas, type LayerVisibility } from './ChartCanvas';
import type { ChartDensityMode, SetupHighlight } from './SmcChartPrimitives';
import type {
  BacktestTrade,
  BarData,
  LiveTick,
  OverlayLayerKey,
  OverlayLayerMeta,
  SmcOverlays,
  TradeItem,
} from '../types';
import type { ChartTimezoneId } from '../utils/timezone';

const DENSITY_STORAGE_KEY = 'smc_chart_density';
const DENSITY_EVENT = 'smc-chart-density-change';

const DENSITY_OPTIONS: Array<{ id: ChartDensityMode; label: string; title: string }> = [
  { id: 'focus', label: 'Odak', title: 'Yalnızca aktif kurulum (primary) ve R:R — en sade görünüm' },
  { id: 'balanced', label: 'Dengeli', title: 'Aktif kurulum + en güncel 3-4 kırılmamış seviye (çakışmasız)' },
  { id: 'all', label: 'Tümü', title: 'Tüm geçmiş ve kırılmış bölgeler dahil (çakışma korumalı)' },
];

function loadSavedDensity(): ChartDensityMode {
  try {
    const raw = window.localStorage.getItem(DENSITY_STORAGE_KEY);
    if (raw === 'focus' || raw === 'balanced' || raw === 'all') return raw;
  } catch {
    // ignore
  }
  return 'balanced';
}

const LAYER_ACTIVE_STYLES: Record<string, string> = {
  purple: 'border-purple-500/50 bg-purple-500/15 text-purple-300',
  cyan: 'border-cyan-500/50 bg-cyan-500/15 text-cyan-300',
  emerald: 'border-emerald-500/50 bg-emerald-500/15 text-emerald-300',
  blue: 'border-blue-500/50 bg-blue-500/15 text-blue-300',
  sky: 'border-sky-500/50 bg-sky-500/15 text-sky-300',
  amber: 'border-amber-500/50 bg-amber-500/15 text-amber-300',
  rose: 'border-rose-500/50 bg-rose-500/15 text-rose-300',
};

const ALL_LAYERS_OFF: LayerVisibility = {
  fvg: false,
  ob: false,
  bos: false,
  swings: false,
  liquidity: false,
  indicators: false,
  markers: false,
  rrBox: true,
};

function layersFromMeta(meta: OverlayLayerMeta[] | undefined, keepRrBox = true): LayerVisibility {
  const next: LayerVisibility = { ...ALL_LAYERS_OFF, rrBox: keepRrBox };
  if (!meta || meta.length === 0) return next;
  for (const m of meta) {
    next[m.key] = Boolean(m.default_visible);
  }
  return next;
}

interface StrategyChartPanelProps {
  chartKey: string;
  strategyId?: string | null;
  strategyName?: string;
  timeframe?: string;
  strategyDefaultTimeframe?: string;
  bars: BarData[];
  overlays?: SmcOverlays | null;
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
  headerLeft?: React.ReactNode;
  headerExtra?: React.ReactNode;
  subHeader?: React.ReactNode;
  className?: string;
}

export const StrategyChartPanel: React.FC<StrategyChartPanelProps> = ({
  chartKey,
  strategyId,
  strategyName,
  timeframe,
  strategyDefaultTimeframe,
  bars,
  overlays,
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
  focusPaddingBars,
  height = 460,
  headerLeft,
  headerExtra,
  subHeader,
  className = '',
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [layers, setLayers] = useState<LayerVisibility>(() =>
    layersFromMeta(overlays?.layers_meta)
  );
  const lastSchemaRef = useRef<string>('');
  const [density, setDensity] = useState<ChartDensityMode>(() => loadSavedDensity());
  const [cleanChart, setCleanChart] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const handleChangeDensity = (next: ChartDensityMode) => {
    setDensity(next);
    setCleanChart(false);
    try {
      window.localStorage.setItem(DENSITY_STORAGE_KEY, next);
      window.dispatchEvent(new CustomEvent(DENSITY_EVENT, { detail: next }));
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    const onDensitySync = (e: Event) => {
      const detail = (e as CustomEvent<ChartDensityMode>).detail;
      if (detail === 'focus' || detail === 'balanced' || detail === 'all') {
        setDensity(detail);
      }
    };
    window.addEventListener(DENSITY_EVENT, onDensitySync);
    return () => window.removeEventListener(DENSITY_EVENT, onDensitySync);
  }, []);

  // 'H' kısayolu ile anında Sadece Mumlar aç/kapa (input içinde yazarken tetiklenmez)
  useEffect(() => {
    const onShortcut = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'h' || e.key === 'H') {
        setCleanChart((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onShortcut);
    return () => window.removeEventListener('keydown', onShortcut);
  }, []);
  const [viewportH, setViewportH] = useState<number>(() =>
    typeof window !== 'undefined' ? window.innerHeight : 860
  );

  // Strateji veya katman şeması değiştiğinde yalnızca o stratejinin geçerli katmanlarını aç
  useEffect(() => {
    const meta = overlays?.layers_meta;
    if (!meta) return;
    const sig = `${overlays?.strategy_id || strategyId || ''}:${meta
      .map((m) => `${m.key}:${m.default_visible ? 1 : 0}`)
      .join(',')}`;
    if (lastSchemaRef.current !== sig) {
      lastSchemaRef.current = sig;
      setLayers((prev) => layersFromMeta(meta, prev.rrBox !== false));
    }
  }, [overlays?.strategy_id, overlays?.layers_meta, strategyId]);

  // Native Fullscreen + Esc + Pencere yeniden boyutlandırma senkronizasyonu
  useEffect(() => {
    const onFsChange = () => {
      const fsEl = document.fullscreenElement;
      if (!fsEl && isFullscreen) {
        setIsFullscreen(false);
      } else if (fsEl === containerRef.current) {
        setIsFullscreen(true);
      }
      setViewportH(window.innerHeight);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isFullscreen) {
        if (document.fullscreenElement) {
          document.exitFullscreen().catch(() => {});
        }
        setIsFullscreen(false);
      }
    };
    const onResize = () => setViewportH(window.innerHeight);
    document.addEventListener('fullscreenchange', onFsChange);
    window.addEventListener('keydown', onKey);
    window.addEventListener('resize', onResize);
    return () => {
      document.removeEventListener('fullscreenchange', onFsChange);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onResize);
    };
  }, [isFullscreen]);

  const toggleFullscreen = async () => {
    const el = containerRef.current;
    if (!isFullscreen) {
      setIsFullscreen(true);
      if (el && el.requestFullscreen) {
        try {
          await el.requestFullscreen();
        } catch {
          // CSS fixed fallback zaten aktif
        }
      }
    } else {
      if (document.fullscreenElement && document.exitFullscreen) {
        try {
          await document.exitFullscreen();
        } catch {
          // ignore
        }
      }
      setIsFullscreen(false);
    }
  };

  const tfLower = timeframe?.toLowerCase();
  const defLower = strategyDefaultTimeframe?.toLowerCase();
  const tfMismatch = Boolean(tfLower && defLower && tfLower !== 'auto' && tfLower !== defLower);
  const effectiveHeight = isFullscreen ? Math.max(420, viewportH - 140) : height;

  return (
    <div
      ref={containerRef}
      className={`flex flex-col rounded-xl border border-slate-800/80 bg-[#0a0f1a] overflow-hidden ${
        isFullscreen ? 'fixed inset-0 z-50 rounded-none border-0' : ''
      } ${className}`}
    >
      {/* Üst Bar: Sol Başlık + Strateji Katman Çubuğu + Ek Aksiyonlar + Tam Ekran */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 px-3.5 py-2.5 bg-[#0a0f1a]">
        <div className="flex flex-wrap items-center gap-2.5 min-w-0">
          {headerLeft}
          {tfMismatch && (
            <span
              className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-300"
              title="Bu grafik stratejinin varsayılan karar zaman diliminden farklı bir periyotta gösteriliyor"
            >
              Grafik: {tfLower?.toUpperCase()} · Varsayılan: {defLower?.toUpperCase()}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Görünüm Yoğunluğu: Odak | Dengeli | Tümü + Sadece Mumlar */}
          <div className="inline-flex items-center rounded-md border border-slate-800 bg-[#070b12] p-0.5">
            {DENSITY_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => handleChangeDensity(opt.id)}
                title={opt.title}
                className={`rounded px-2 py-0.5 text-[10px] font-semibold transition ${
                  !cleanChart && density === opt.id
                    ? 'bg-blue-600 text-white shadow-xs'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setCleanChart((prev) => !prev)}
            title={
              cleanChart
                ? 'Çizimleri Geri Göster (Kısayol: H)'
                : 'Sadece Mumları Göster — Tüm Çizimleri Geçici Gizle (Kısayol: H)'
            }
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition ${
              cleanChart
                ? 'border-amber-500/60 bg-amber-500/15 text-amber-300'
                : 'border-slate-800 bg-[#070b12] text-slate-400 hover:border-slate-700 hover:text-slate-200'
            }`}
          >
            {cleanChart ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            <span className="hidden md:inline">{cleanChart ? 'Gizli' : 'Mumlar'}</span>
          </button>

          {/* Aktif Stratejinin Geçerli Gösterge Katmanları (Dinamik) */}
          <div className={`flex flex-wrap items-center gap-1.5 ${cleanChart ? 'opacity-40' : ''}`}>
            <Layers className="h-3.5 w-3.5 text-slate-500 mr-0.5" />
            {(overlays?.layers_meta || []).map((m) => {
              const isOn = Boolean(layers[m.key as OverlayLayerKey]);
              const activeCls = LAYER_ACTIVE_STYLES[m.color] || LAYER_ACTIVE_STYLES.blue;
              return (
                <button
                  key={m.key}
                  type="button"
                  onClick={() =>
                    setLayers((prev) => ({
                      ...prev,
                      [m.key]: !prev[m.key as OverlayLayerKey],
                    }))
                  }
                  title={`${strategyName || 'Strateji'} · ${m.label} (${m.count} öğe)`}
                  className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                    isOn
                      ? activeCls
                      : 'border-slate-800 bg-transparent text-slate-500 hover:text-slate-300'
                  }`}
                >
                  <span>{m.label}</span>
                  {m.count > 0 && <span className="font-num text-[9px] opacity-75">{m.count}</span>}
                </button>
              );
            })}
            {overlays && (overlays.layers_meta?.length ?? 0) === 0 && (
              <span className="text-[11px] text-slate-500">Özel katman yok</span>
            )}
            {backtestTrades.length === 0 && (
              <button
                type="button"
                onClick={() =>
                  setLayers((prev) => ({
                    ...prev,
                    rrBox: prev.rrBox === false,
                  }))
                }
                title="Canlı Kurulum ve Açık Pozisyon SL/TP (R:R) Kutusunu Göster / Gizle"
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                  layers.rrBox !== false
                    ? LAYER_ACTIVE_STYLES.emerald
                    : 'border-slate-800 bg-transparent text-slate-500 hover:text-slate-300'
                }`}
              >
                <span>SL/TP Kutusu</span>
              </button>
            )}
          </div>

          {headerExtra}

          {/* Tam Ekran / Küçült Butonu (Canlı Kokpit & Backtest Ortak) */}
          <button
            type="button"
            onClick={toggleFullscreen}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition ${
              isFullscreen
                ? 'border-blue-500/60 bg-blue-600 text-white'
                : 'border-slate-800 bg-[#070b12] text-slate-300 hover:border-blue-500/60 hover:text-white'
            }`}
            title={isFullscreen ? 'Tam Ekrandan Çık (Esc)' : 'Grafiği Tam Ekran Yap'}
          >
            {isFullscreen ? (
              <>
                <Minimize2 className="h-3.5 w-3.5" />
                <span>Küçült</span>
              </>
            ) : (
              <>
                <Maximize2 className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Tam Ekran</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Alt Şerit (Kurulum Özeti veya Seçili İşlem + UID / Etiket Şeridi) */}
      {subHeader}

      {/* TradingView Lightweight Charts Tuvali */}
      <div
        className={`relative ${isFullscreen ? 'flex-1 min-h-0' : ''}`}
        style={isFullscreen ? undefined : { height: `${effectiveHeight}px` }}
      >
        <ChartCanvas
          chartKey={`${chartKey}-${isFullscreen ? 'fs' : 'std'}`}
          strategyId={strategyId}
          bars={bars}
          overlays={overlays}
          layers={layers}
          density={density}
          cleanChart={cleanChart}
          liveTick={liveTick}
          digits={digits}
          timezone={timezone}
          sourceLabel={sourceLabel}
          onBarRollover={onBarRollover}
          setupHighlight={setupHighlight}
          openPositions={openPositions}
          backtestTrades={backtestTrades}
          selectedTrade={selectedTrade}
          showAllTrades={showAllTrades}
          focusTrade={focusTrade}
          focusAnchorEpoch={focusAnchorEpoch}
          focusPaddingBars={focusPaddingBars}
          height={effectiveHeight}
        />
      </div>
    </div>
  );
};
