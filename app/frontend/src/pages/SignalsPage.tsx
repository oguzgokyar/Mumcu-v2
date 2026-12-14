/**
 * Sinyaller Sayfası (Etkin İşlemler, Geçmiş İşlemler ve Geçmiş/Aktif Sinyaller).
 *
 * Canlı Takip Kokpiti ve Backtest Stüdyosu ile %100 aynı kaynakları kullanır:
 * - Sol Panel (%72): Ortak `StrategyChartPanel` -> `ChartCanvas` -> `SmcVisualPrimitive`
 *   (Backend'de aynı `chart_overlays.py` -> `build_strategy_chart_bundle` hattı).
 * - Sağ Üst: Emrin / Sinyalin bilgisi + kendi emir stratejisine uygun giriş açıklaması ve
 *   ortak `StrategyDecisionSummaryBlock` (Karar Kontrol Listesi).
 * - Sağ Orta: Ortak `AllStrategiesDecisionsCard` (Emrin açıldığı andaki diğer stratejilerin durumu;
 *   tıklandığında sol grafiği o stratejinin o andaki katmanlarına geçirir).
 * - Sağ Alt: Diğer Geçmiş İşlemler & Sinyaller hızlı geçiş listesi.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  ExternalLink,
  History,
  Link2,
  Play,
  RefreshCw,
  RotateCcw,
  Sparkles,
} from 'lucide-react';
import {
  StrategyDecisionSummaryBlock,
  getDecisionSetupBadgeClass,
} from '../components/CockpitCards';
import { StrategyChartPanel } from '../components/StrategyChartPanel';
import { api } from '../services/api';
import type {
  LiveTick,
  SignalInspectKind,
  SignalItem,
  SignalsCockpitResponse,
  StrategyMeta,
  TradeItem,
} from '../types';
import { buildSignalsUrl, copyShareUrl } from '../utils/router';
import {
  formatDateTimeInTz,
  formatTimeInTz,
  type ChartTimezoneId,
} from '../utils/timezone';

const TIMEFRAMES = ['1m', '5m', '15m', '30m', '1h', '4h', '1d'];

interface Props {
  selectedKind?: SignalInspectKind;
  selectedRef?: string;
  overrideStrategyId?: string;
  overrideTimeframe?: string;
  timezone: ChartTimezoneId;
  strategies: StrategyMeta[];
  liveTicks: Record<string, LiveTick>;
  onSelectRecord: (
    kind: SignalInspectKind,
    ref: string,
    opts?: {
      strategyId?: string | null;
      ownStrategyId?: string | null;
      timeframe?: string | null;
      ownTimeframe?: string | null;
      replace?: boolean;
    }
  ) => void;
  onOpenInLive: (symbol: string, strategyId: string, timeframe: string) => void;
  onSummaryDirty?: () => void;
}

function formatDurationMin(mins?: number | null): string {
  if (mins == null || !Number.isFinite(mins)) return 'Devam ediyor';
  if (mins < 1) return '< 1 dk';
  if (mins < 60) return `${Math.round(mins)} dk`;
  const h = Math.floor(mins / 60);
  const m = Math.round(mins % 60);
  if (h < 24) return m > 0 ? `${h}s ${m}dk` : `${h} saat`;
  const d = Math.floor(h / 24);
  const remH = h % 24;
  return remH > 0 ? `${d}g ${remH}s` : `${d} gün`;
}

export const SignalsPage: React.FC<Props> = ({
  selectedKind,
  selectedRef,
  overrideStrategyId,
  overrideTimeframe,
  timezone,
  strategies,
  liveTicks,
  onSelectRecord,
  onOpenInLive,
  onSummaryDirty,
}) => {
  const [feedTrades, setFeedTrades] = useState<TradeItem[]>([]);
  const [feedSignals, setFeedSignals] = useState<SignalItem[]>([]);
  const [feedLoading, setFeedLoading] = useState(false);

  const [data, setData] = useState<SignalsCockpitResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);

  // Sağ alt liste sekmeleri ve filtreleri
  const [listTab, setListTab] = useState<'trades' | 'signals'>(() =>
    selectedKind === 'signal' ? 'signals' : 'trades'
  );
  const [symbolFilter, setSymbolFilter] = useState<'ALL' | 'CURRENT'>('ALL');

  const genRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (selectedKind === 'signal') {
      setListTab('signals');
    } else if (selectedKind === 'trade' || selectedKind === 'position') {
      setListTab('trades');
    }
  }, [selectedKind]);

  const loadFeed = useCallback(async () => {
    setFeedLoading(true);
    try {
      const res = await api.getSignalsFeed(140);
      setFeedTrades(res.trades);
      setFeedSignals(res.signals);
      return res;
    } catch (err) {
      setError((err as Error).message);
      return null;
    } finally {
      setFeedLoading(false);
    }
  }, []);

  // İlk açılışta URL'de ref yoksa otomatik olarak en güncel etkin işlemi, yoksa son geçmiş işlemi/sinyali seç
  useEffect(() => {
    let cancelled = false;
    loadFeed().then((res) => {
      if (cancelled || !res) return;
      if (!selectedRef) {
        if (res.trades.length > 0) {
          const first = res.trades[0];
          const k: SignalInspectKind = first.status === 'OPEN' ? 'position' : 'trade';
          onSelectRecord(k, String(first.id), { replace: true });
        } else if (res.signals.length > 0) {
          const firstSig = res.signals[0];
          setListTab('signals');
          onSelectRecord('signal', firstSig.signal_uid, { replace: true });
        }
      }
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadCockpit = useCallback(
    async (silent = false) => {
      if (!selectedRef || !selectedKind) return;
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      const myGen = ++genRef.current;

      if (!silent) setLoading(true);
      setError(null);
      try {
        const res = await api.getSignalsCockpit(
          {
            kind: selectedKind,
            ref: selectedRef,
            strategy_id: overrideStrategyId,
            timeframe: overrideTimeframe,
          },
          ctrl.signal
        );
        if (myGen === genRef.current) {
          setData(res);
        }
      } catch (err) {
        if ((err as Error).name === 'AbortError') return;
        if (myGen === genRef.current) {
          setError((err as Error).message);
        }
      } finally {
        if (myGen === genRef.current) setLoading(false);
      }
    },
    [selectedKind, selectedRef, overrideStrategyId, overrideTimeframe]
  );

  useEffect(() => {
    loadCockpit();
    return () => {
      abortRef.current?.abort();
    };
  }, [loadCockpit]);

  // Etkin (canlı) işlem inceleniyorsa periyodik olarak bar ve açık pozisyon listesini tazele
  useEffect(() => {
    if (!data?.is_live) return;
    const timer = window.setInterval(() => {
      void loadCockpit(true);
      void loadFeed();
    }, 15000);
    return () => window.clearInterval(timer);
  }, [data?.is_live, loadCockpit, loadFeed]);

  const activeSymbol = data?.symbol || '';
  const digits = data?.spec.digits ?? 2;
  const activeStrategyId = data?.selected_strategy_id || data?.own_strategy_id || '';
  const ownStrategyId = data?.own_strategy_id || '';
  const activeTimeframe = (data?.timeframe || data?.own_timeframe || '15m').toLowerCase();
  const ownTimeframe = (data?.own_timeframe || '15m').toLowerCase();
  const isViewingCustomLens =
    (activeStrategyId && ownStrategyId && activeStrategyId !== ownStrategyId) ||
    activeTimeframe !== ownTimeframe;

  const activeStratMeta =
    strategies.find((s) => s.id === activeStrategyId) ||
    strategies.find((s) => s.id === ownStrategyId);

  const liveTick = data?.is_live ? liveTicks[activeSymbol] || data?.tick || null : null;

  const filteredTrades = useMemo(() => {
    if (symbolFilter === 'CURRENT' && activeSymbol) {
      return feedTrades.filter((t) => t.symbol === activeSymbol);
    }
    return feedTrades;
  }, [feedTrades, symbolFilter, activeSymbol]);

  const filteredSignals = useMemo(() => {
    if (symbolFilter === 'CURRENT' && activeSymbol) {
      return feedSignals.filter((s) => s.symbol === activeSymbol);
    }
    return feedSignals;
  }, [feedSignals, symbolFilter, activeSymbol]);

  // Önceki / Sonraki kayıt gezinmesi
  const navSequence = useMemo(() => {
    if (listTab === 'signals') {
      return filteredSignals.map((s) => ({
        kind: 'signal' as SignalInspectKind,
        ref: s.signal_uid,
        label: `${s.symbol} (${s.signal_uid})`,
      }));
    }
    return filteredTrades.map((t) => ({
      kind: (t.status === 'OPEN' ? 'position' : 'trade') as SignalInspectKind,
      ref: String(t.id),
      label: `#${t.id} ${t.symbol}`,
    }));
  }, [listTab, filteredSignals, filteredTrades]);

  const currentNavIndex = useMemo(() => {
    if (!selectedRef) return -1;
    return navSequence.findIndex(
      (item) =>
        item.ref === selectedRef ||
        (data?.trade && item.ref === String(data.trade.id) && listTab === 'trades') ||
        (data?.signal && item.ref === data.signal.signal_uid && listTab === 'signals')
    );
  }, [navSequence, selectedRef, data?.trade, data?.signal, listTab]);

  const handleChangeStrategyLens = (nextSid: string) => {
    if (!selectedRef || !selectedKind) return;
    onSelectRecord(selectedKind, selectedRef, {
      strategyId: nextSid,
      ownStrategyId,
      timeframe: activeTimeframe,
      ownTimeframe,
    });
  };

  const handleChangeTimeframeLens = (nextTf: string) => {
    if (!selectedRef || !selectedKind) return;
    onSelectRecord(selectedKind, selectedRef, {
      strategyId: activeStrategyId,
      ownStrategyId,
      timeframe: nextTf,
      ownTimeframe,
    });
  };

  const handleResetToOrderLens = () => {
    if (!selectedRef || !selectedKind) return;
    onSelectRecord(selectedKind, selectedRef, {
      strategyId: ownStrategyId,
      ownStrategyId,
      timeframe: ownTimeframe,
      ownTimeframe,
    });
  };

  const handleCopyShareLink = async () => {
    if (!selectedRef || !selectedKind) return;
    const url = buildSignalsUrl(data?.resolved_kind || selectedKind, selectedRef, {
      strategyId: activeStrategyId,
      ownStrategyId,
      timeframe: activeTimeframe,
      ownTimeframe,
    });
    await copyShareUrl(url);
    setCopiedLink(true);
    window.setTimeout(() => setCopiedLink(false), 1800);
  };

  const handleCloseOpenPosition = async (tradeId: number) => {
    setActionBusy(true);
    try {
      await api.closePosition(tradeId);
      onSummaryDirty?.();
      await loadFeed();
      onSelectRecord('trade', String(tradeId), { replace: true });
      await loadCockpit();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setActionBusy(false);
    }
  };

  const handleExecuteActiveSignal = async (signalId: number) => {
    setActionBusy(true);
    try {
      const res = await api.executeSignal(signalId, false);
      onSummaryDirty?.();
      await loadFeed();
      setListTab('trades');
      onSelectRecord('position', String(res.trade.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setActionBusy(false);
    }
  };

  const trade = data?.trade || null;
  const sig = data?.signal || null;
  const decision = data?.decision || null;
  const setupBadge = getDecisionSetupBadgeClass(decision?.setup);

  const activePnl =
    trade?.status === 'OPEN' ? (trade.unrealized_pnl ?? 0) : (trade?.pnl ?? 0);
  const activeR = trade?.r_multiple ?? 0;

  // Sinyalin veya işlemin önceki 50 ve sonraki 50 mumunu göstermek için odak çapa noktası.
  // NOT: Hook'lar her render'da aynı sırada çağrılmalı; bu yüzden erken return'den ÖNCE olmalı.
  const focusAnchorEpoch = useMemo(() => {
    if (data?.resolved_kind === 'signal' && sig) {
      const ep = Math.floor(new Date(sig.created_at).getTime() / 1000);
      return Number.isFinite(ep) ? { start: ep, end: ep } : null;
    }
    if (trade) {
      const startEp = Math.floor(new Date(trade.entry_time).getTime() / 1000);
      const endEp = trade.exit_time
        ? Math.floor(new Date(trade.exit_time).getTime() / 1000)
        : startEp;
      return Number.isFinite(startEp) ? { start: startEp, end: Math.max(startEp, endEp) } : null;
    }
    return null;
  }, [data?.resolved_kind, sig, trade]);

  // Henüz hiçbir işlem veya sinyal yoksa temiz boş durum
  if (!feedLoading && !loading && !selectedRef && feedTrades.length === 0 && feedSignals.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-10 text-center space-y-3">
        <div className="mx-auto h-11 w-11 rounded-xl bg-blue-500/15 text-blue-400 flex items-center justify-center">
          <History className="h-5 w-5" />
        </div>
        <h2 className="text-sm font-semibold text-white">Henüz Kayıtlı İşlem veya Sinyal Yok</h2>
        <p className="text-xs text-slate-400 max-w-md mx-auto">
          Otopilot bir sinyal ürettiğinde veya paper işlem açılıp kapandığında; emrin kendi
          stratejisine ait grafik kurulumunu, diğer stratejilerin o andaki durumunu ve tüm geçmişi
          burada Canlı Takip düzeninde inceleyebilirsiniz.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {/* Üst Emir / Sinyal Bağlam & Zaman Dilimi Şeridi */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-[#0d1320] px-3 py-2">
        <div className="flex flex-wrap items-center gap-2">
          {trade ? (
            <>
              <span
                className={`rounded-md border px-2 py-0.5 text-[11px] font-bold ${
                  trade.status === 'OPEN'
                    ? 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300'
                    : (trade.pnl ?? 0) >= 0
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                      : 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                }`}
              >
                {trade.status === 'OPEN' ? `ETKİN İŞLEM #${trade.id}` : `GEÇMİŞ İŞLEM #${trade.id}`}
              </span>
              <span
                className={`rounded px-1.5 py-0.5 text-[11px] font-bold ${
                  trade.direction === 'BUY'
                    ? 'bg-emerald-500/15 text-emerald-400'
                    : 'bg-rose-500/15 text-rose-400'
                }`}
              >
                {trade.direction}
              </span>
              <span className="text-xs font-bold text-white">{trade.symbol}</span>
              <span className="text-xs text-slate-400">
                · {data?.own_strategy_name || trade.strategy_name}
              </span>
            </>
          ) : sig ? (
            <>
              <span className="rounded-md border border-purple-500/40 bg-purple-500/15 px-2 py-0.5 text-[11px] font-bold text-purple-300">
                SİNYAL · {sig.signal_uid}
              </span>
              <span
                className={`rounded px-1.5 py-0.5 text-[11px] font-bold ${
                  sig.direction === 'BUY'
                    ? 'bg-emerald-500/15 text-emerald-400'
                    : 'bg-rose-500/15 text-rose-400'
                }`}
              >
                {sig.direction}
              </span>
              <span className="text-xs font-bold text-white">{sig.symbol}</span>
              <span className="text-xs text-slate-400">· {sig.strategy_name}</span>
            </>
          ) : (
            <span className="text-xs text-slate-400">Kayıt yükleniyor...</span>
          )}

          {isViewingCustomLens && (
            <button
              type="button"
              onClick={handleResetToOrderLens}
              className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-300 hover:bg-amber-500/25"
              title="Emrin açıldığı kendi strateji ve zaman dilimine dön"
            >
              <RotateCcw className="h-3 w-3" />
              ★ Emir Stratejisine Dön ({ownTimeframe.toUpperCase()})
            </button>
          )}
        </div>

        {/* Zaman Dilimi, Paylaşım & Canlı Takip Geçişi */}
        <div className="flex flex-wrap items-center gap-1">
          {TIMEFRAMES.map((tf) => {
            const isOwnTf = ownTimeframe === tf;
            return (
              <button
                key={tf}
                type="button"
                onClick={() => handleChangeTimeframeLens(tf)}
                title={isOwnTf ? 'Emrin açıldığı kendi zaman dilimi' : undefined}
                className={`relative rounded-md px-2 py-1 text-xs font-medium transition ${
                  activeTimeframe === tf
                    ? 'bg-blue-600 text-white'
                    : isOwnTf
                      ? 'border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20'
                      : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                }`}
              >
                {tf.toUpperCase()}
                {isOwnTf && (
                  <span
                    className={`ml-1 text-[9px] ${
                      activeTimeframe === tf ? 'text-amber-200' : 'text-amber-400'
                    }`}
                  >
                    ★
                  </span>
                )}
              </button>
            );
          })}

          <button
            type="button"
            onClick={handleCopyShareLink}
            disabled={!selectedRef}
            className="ml-1 inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:border-blue-500 hover:text-white disabled:opacity-40"
            title="Bu işlemin / sinyalin özel paylaşım bağlantısını kopyala"
          >
            {copiedLink ? (
              <Check className="h-3.5 w-3.5 text-emerald-400" />
            ) : (
              <Link2 className="h-3.5 w-3.5 text-blue-400" />
            )}
            <span>{copiedLink ? 'Link Kopyalandı' : 'Linki Paylaş'}</span>
          </button>

          {activeSymbol && (
            <button
              type="button"
              onClick={() =>
                onOpenInLive(
                  activeSymbol,
                  ownStrategyId || activeStrategyId,
                  ownTimeframe || activeTimeframe
                )
              }
              className="inline-flex items-center gap-1 rounded-md border border-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:border-blue-500 hover:text-white"
              title="Bu sembol ve stratejinin güncel canlı grafiğine geç"
            >
              <ExternalLink className="h-3 w-3" />
              <span className="hidden sm:inline">Canlı Takip</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              void loadFeed();
              void loadCockpit();
            }}
            className="rounded-md border border-slate-800 p-1.5 text-slate-400 hover:text-white"
            title="Yenile"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading || feedLoading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {data?.lifecycle_note && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          {data.lifecycle_note}
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Ana Alan: Sol %72 (Üstte Grafik + Altında Grid Olarak Emir/Sinyal Bilgisi ve O Anki Tüm Stratejiler) | Sağ %28 (Üstte İşlemler & Sinyaller Listesi) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
        <div className="lg:col-span-8 xl:col-span-9 flex flex-col gap-3">
          <StrategyChartPanel
            chartKey={`signals-${data?.resolved_kind || selectedKind}-${selectedRef}-${activeSymbol}-${activeTimeframe}-${activeStrategyId}`}
            strategyId={activeStrategyId}
            strategyName={activeStratMeta?.name || data?.own_strategy_name}
            timeframe={activeTimeframe}
            strategyDefaultTimeframe={ownTimeframe}
            bars={data?.bars || []}
            overlays={data?.overlays}
            liveTick={liveTick}
            digits={digits}
            timezone={timezone}
            sourceLabel={data?.price_basis || data?.source}
            openPositions={data?.open_positions || []}
            selectedTrade={data?.chart_trade || null}
            focusTrade={data?.chart_trade || null}
            focusAnchorEpoch={focusAnchorEpoch}
            focusPaddingBars={50}
            showAllTrades={false}
            setupHighlight={
              data?.resolved_kind === 'signal' && data.is_live && sig
                ? {
                    direction: sig.direction,
                    stageCode: 'READY',
                    zoneTop: decision?.zone_top,
                    zoneBottom: decision?.zone_bottom,
                    entry: sig.entry_price,
                    sl: sig.stop_loss,
                    tp1: sig.take_profit_1,
                    label: sig.strategy_name,
                  }
                : null
            }
            height={520}
            headerLeft={
              <div className="flex items-center gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-bold text-white">
                      {activeSymbol || '—'}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
                      {data?.spec.asset_class || 'market'}
                    </span>
                    <span className="text-[11px] text-slate-500">
                      {data?.price_basis || data?.source || ''}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {data?.spec.name || activeSymbol}
                    {trade
                      ? ` · Giriş: ${formatDateTimeInTz(trade.entry_time, timezone)}`
                      : sig
                        ? ` · Sinyal: ${formatDateTimeInTz(sig.created_at, timezone)}`
                        : ''}
                  </p>
                </div>

                {liveTick && (
                  <div className="rounded-lg bg-slate-900/90 border border-slate-800 px-2.5 py-1">
                    <div className="font-num text-base font-semibold text-white leading-tight">
                      {liveTick.mid.toFixed(digits)}
                    </div>
                    <div className="font-num text-[10px] text-emerald-400">Canlı Akış Aktif</div>
                  </div>
                )}
              </div>
            }
            headerExtra={
              navSequence.length > 1 ? (
                <div className="inline-flex items-center rounded-lg border border-slate-800 bg-[#070b12]">
                  <button
                    type="button"
                    disabled={currentNavIndex <= 0}
                    onClick={() => {
                      if (currentNavIndex > 0) {
                        const prev = navSequence[currentNavIndex - 1];
                        onSelectRecord(prev.kind, prev.ref);
                      }
                    }}
                    className="inline-flex items-center gap-0.5 px-2 py-1 text-[11px] text-slate-300 hover:text-white disabled:opacity-35"
                    title="Listedeki daha yeni kayda geç"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    Önceki
                  </button>
                  <span className="font-num border-x border-slate-800 px-2 py-1 text-[11px] text-blue-300">
                    {currentNavIndex >= 0 ? currentNavIndex + 1 : '-'} / {navSequence.length}
                  </span>
                  <button
                    type="button"
                    disabled={currentNavIndex < 0 || currentNavIndex >= navSequence.length - 1}
                    onClick={() => {
                      if (currentNavIndex >= 0 && currentNavIndex < navSequence.length - 1) {
                        const nxt = navSequence[currentNavIndex + 1];
                        onSelectRecord(nxt.kind, nxt.ref);
                      }
                    }}
                    className="inline-flex items-center gap-0.5 px-2 py-1 text-[11px] text-slate-300 hover:text-white disabled:opacity-35"
                    title="Listedeki bir önceki geçmiş kayda geç"
                  >
                    Sonraki
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              ) : undefined
            }
            subHeader={
              decision ? (
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/70 bg-[#080d17] px-3.5 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span className={`rounded border px-2 py-0.5 text-[11px] font-semibold ${setupBadge}`}>
                      {activeStrategyId === ownStrategyId
                        ? `${decision.setup !== 'NONE' ? decision.setup : decision.stage_code} · EMİR ANI KURULUMU`
                        : `${decision.setup !== 'NONE' ? decision.setup : decision.stage_code} · O ANKİ DURUM`}
                    </span>
                    <span className="font-medium text-slate-200">{decision.strategy_name}</span>
                    <span className="text-slate-400 text-[11px] truncate">— {decision.reason}</span>
                  </div>

                  <div className="flex flex-wrap items-center gap-3 font-num text-[11px]">
                    {trade ? (
                      <>
                        <span className="text-blue-300">
                          Giriş: {trade.entry_price.toFixed(digits)}
                        </span>
                        {trade.exit_price != null && (
                          <span className={activePnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                            Çıkış: {trade.exit_price.toFixed(digits)}
                          </span>
                        )}
                        <span className="text-rose-400">SL: {trade.stop_loss.toFixed(digits)}</span>
                        <span className="text-emerald-400">TP: {trade.take_profit.toFixed(digits)}</span>
                      </>
                    ) : sig ? (
                      <>
                        <span className="text-blue-300">
                          Giriş: {sig.entry_price.toFixed(digits)}
                        </span>
                        <span className="text-rose-400">SL: {sig.stop_loss.toFixed(digits)}</span>
                        <span className="text-emerald-400">TP1: {sig.take_profit_1.toFixed(digits)}</span>
                      </>
                    ) : null}
                  </div>
                </div>
              ) : undefined
            }
          />

          {/* Grafiğin Altı: Emir / Sinyal Bilgisi + Emir Stratejisi Açıklaması (2 Sütunlu Grid) */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 items-start">
            {/* Sol Grid: Emrin / Sinyalin Bilgisi + Zaman Çizelgesi */}
            <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5 space-y-3">
              {trade ? (
                <>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-semibold text-white">
                          Emir Bilgisi (#{trade.id})
                        </span>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            trade.status === 'OPEN'
                              ? 'bg-cyan-500/15 text-cyan-300'
                              : 'bg-slate-800 text-slate-300'
                          }`}
                        >
                          {trade.status === 'OPEN'
                            ? 'ETKİN'
                            : trade.exit_reason_label || trade.exit_reason || 'KAPANDI'}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5">
                        {trade.strategy_name} · {trade.timeframe.toUpperCase()} ·{' '}
                        <span className="font-num">{trade.lot_size} lot</span>
                      </div>
                    </div>

                    <div className="text-right font-num">
                      <div
                        className={`text-base font-bold ${
                          activePnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {activePnl >= 0 ? '+' : ''}${activePnl.toFixed(2)}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {activeR >= 0 ? '+' : ''}
                        {activeR}R · Plan {trade.planned_rr ?? 2}R
                      </div>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-1.5 text-[11px] font-num">
                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
                      <div className="text-[10px] font-sans text-slate-500">Giriş Fiyatı</div>
                      <div className="text-blue-300 font-semibold">
                        {trade.entry_price.toFixed(digits)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {formatDateTimeInTz(trade.entry_time, timezone)}
                      </div>
                    </div>

                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
                      <div className="text-[10px] font-sans text-slate-500">
                        {trade.status === 'OPEN' ? 'Güncel Fiyat' : 'Çıkış Fiyatı'}
                      </div>
                      <div
                        className={`font-semibold ${
                          activePnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {(trade.status === 'OPEN'
                          ? trade.current_price ?? trade.entry_price
                          : trade.exit_price ?? trade.entry_price
                        ).toFixed(digits)}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        {trade.exit_time
                          ? formatDateTimeInTz(trade.exit_time, timezone)
                          : formatDurationMin(trade.duration_min)}
                      </div>
                    </div>

                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
                      <div className="text-[10px] font-sans text-slate-500">Stop Loss / Risk</div>
                      <div className="text-rose-400">{trade.stop_loss.toFixed(digits)}</div>
                      <div className="text-[10px] text-slate-500">
                        ${(trade.sl_risk_usd ?? 0).toFixed(0)} · {trade.risk_pips ?? 0}p
                      </div>
                    </div>

                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
                      <div className="text-[10px] font-sans text-slate-500">Hedef TP / Süre</div>
                      <div className="text-emerald-400">{trade.take_profit.toFixed(digits)}</div>
                      <div className="text-[10px] font-sans text-slate-500">
                        {formatDurationMin(trade.duration_min)}
                      </div>
                    </div>
                  </div>

                  {trade.status === 'OPEN' && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => handleCloseOpenPosition(trade.id)}
                      className="w-full rounded-lg border border-rose-500/40 bg-rose-500/10 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                    >
                      {actionBusy ? 'Kapatılıyor...' : 'Etkin Pozisyonu Şimdi Kapat'}
                    </button>
                  )}
                </>
              ) : sig ? (
                <>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-semibold text-white">Sinyal Bilgisi</span>
                        <span className="rounded bg-purple-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-purple-300">
                          {sig.status}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5">
                        {sig.strategy_name} · {sig.timeframe.toUpperCase()}
                      </div>
                    </div>
                    <span className="font-num text-sm font-bold text-blue-300">
                      Skor {sig.score}
                    </span>
                  </div>

                  <div className="grid grid-cols-3 gap-1.5 text-[11px] font-num">
                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2 py-1.5">
                      <div className="text-[9px] font-sans text-slate-500">Giriş</div>
                      <div className="text-blue-300">{sig.entry_price.toFixed(digits)}</div>
                    </div>
                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2 py-1.5">
                      <div className="text-[9px] font-sans text-slate-500">SL</div>
                      <div className="text-rose-400">{sig.stop_loss.toFixed(digits)}</div>
                    </div>
                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2 py-1.5">
                      <div className="text-[9px] font-sans text-slate-500">TP1</div>
                      <div className="text-emerald-400">{sig.take_profit_1.toFixed(digits)}</div>
                    </div>
                  </div>

                  {sig.invalidation_label && (
                    <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
                      Sonuç: {sig.invalidation_label}
                    </div>
                  )}

                  {sig.linked_trade_id && (
                    <button
                      type="button"
                      onClick={() => {
                        setListTab('trades');
                        onSelectRecord('trade', String(sig.linked_trade_id));
                      }}
                      className="w-full rounded-lg border border-blue-500/40 bg-blue-500/10 py-1.5 text-xs font-medium text-blue-300 hover:bg-blue-500/20"
                    >
                      Bu Sinyalden Açılan İşlemi Gör (#{sig.linked_trade_id}) →
                    </button>
                  )}

                  {sig.status === 'ACTIVE' && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => handleExecuteActiveSignal(sig.id)}
                      className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-blue-600 py-1.5 text-xs font-medium text-white hover:bg-blue-500 disabled:opacity-50"
                    >
                      <Play className="h-3.5 w-3.5" />
                      Paper Emir Aç
                    </button>
                  )}
                </>
              ) : null}

              {/* Olay Zaman Çizelgesi (Varsa) */}
              {data?.audit_timeline && data.audit_timeline.length > 0 && (
                <div className="pt-2 border-t border-slate-800/70 space-y-1">
                  <div className="flex items-center gap-1 text-[10px] font-medium text-slate-400">
                    <Clock className="h-3 w-3" />
                    Emir Zaman Çizelgesi
                  </div>
                  {data.audit_timeline.slice(-4).map((ev) => (
                    <div
                      key={ev.id}
                      className="rounded border border-slate-800/60 bg-[#090e18] px-2 py-1 text-[10px] text-slate-300 flex items-start justify-between gap-2"
                    >
                      <span className="leading-snug">{ev.summary}</span>
                      <span className="font-num text-slate-500 shrink-0">
                        {formatTimeInTz(ev.ts, timezone)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Sağ Grid: Strateji Karar Açıklaması & Karar Kontrol Listesi */}
            <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                  <Sparkles className="h-3.5 w-3.5 text-blue-400" />
                  {activeStrategyId === ownStrategyId
                    ? 'Strateji Karar Açıklaması'
                    : 'Seçili Stratejinin O Anki Durumu'}
                </div>
              </div>

              <select
                value={activeStrategyId}
                onChange={(e) => handleChangeStrategyLens(e.target.value)}
                className="w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-slate-100 focus:border-blue-500 focus:outline-none"
              >
                {strategies.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.id === ownStrategyId ? `★ ${s.name} (Sinyal Stratejisi)` : s.name}
                  </option>
                ))}
              </select>

              {decision && (
                <StrategyDecisionSummaryBlock
                  decision={decision}
                  digits={digits}
                  showLevels={activeStrategyId !== ownStrategyId}
                  readySuffix="SİNYALİ"
                />
              )}
            </div>
          </div>
        </div>

        {/* Sağ Sütun (Yukarı Kaydırıldı): İşlemler & Sinyaller Hızlı Geçiş Listesi */}
        <div className="lg:col-span-4 xl:col-span-3 flex flex-col gap-3">
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="inline-flex rounded-lg border border-slate-800 bg-[#070b12] p-0.5">
                <button
                  type="button"
                  onClick={() => setListTab('trades')}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                    listTab === 'trades'
                      ? 'bg-blue-600 text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  İşlemler ({filteredTrades.length})
                </button>
                <button
                  type="button"
                  onClick={() => setListTab('signals')}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                    listTab === 'signals'
                      ? 'bg-blue-600 text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Sinyaller ({filteredSignals.length})
                </button>
              </div>

              {activeSymbol && (
                <button
                  type="button"
                  onClick={() =>
                    setSymbolFilter((prev) => (prev === 'ALL' ? 'CURRENT' : 'ALL'))
                  }
                  className={`rounded-md border px-2 py-1 text-[10px] font-medium transition ${
                    symbolFilter === 'CURRENT'
                      ? 'border-blue-500/50 bg-blue-500/15 text-blue-300'
                      : 'border-slate-800 bg-[#090e18] text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {symbolFilter === 'CURRENT' ? `Sadece ${activeSymbol}` : 'Tüm Semboller'}
                </button>
              )}
            </div>

            <div className="space-y-1.5 max-h-[680px] overflow-y-auto pr-1">
              {listTab === 'trades' ? (
                filteredTrades.length > 0 ? (
                  filteredTrades.map((item) => {
                    const isSelected = Boolean(trade && trade.id === item.id);
                    const itemPnl =
                      item.status === 'OPEN' ? (item.unrealized_pnl ?? 0) : (item.pnl ?? 0);
                    const itemKind: SignalInspectKind =
                      item.status === 'OPEN' ? 'position' : 'trade';
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => onSelectRecord(itemKind, String(item.id))}
                        className={`w-full rounded-lg border px-2.5 py-2 text-left transition ${
                          isSelected
                            ? 'border-blue-500/60 bg-blue-500/10'
                            : 'border-slate-800/70 bg-[#090e18] hover:border-slate-700'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${
                                item.direction === 'BUY'
                                  ? 'bg-emerald-500/15 text-emerald-400'
                                  : 'bg-rose-500/15 text-rose-400'
                              }`}
                            >
                              {item.direction}
                            </span>
                            <span className="text-xs font-semibold text-white">{item.symbol}</span>
                            <span className="font-num text-[10px] text-slate-500">#{item.id}</span>
                            {item.status === 'OPEN' && (
                              <span className="inline-flex items-center gap-1 rounded bg-cyan-500/15 px-1.5 py-0.5 text-[9px] font-semibold text-cyan-300">
                                <Activity className="h-2.5 w-2.5" />
                                ETKİN
                              </span>
                            )}
                          </div>
                          <span
                            className={`font-num text-xs font-semibold shrink-0 ${
                              itemPnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {itemPnl >= 0 ? '+' : ''}${itemPnl.toFixed(2)}
                            {item.r_multiple != null && (
                              <span className="text-[10px] font-normal ml-1">
                                ({item.r_multiple >= 0 ? '+' : ''}
                                {item.r_multiple}R)
                              </span>
                            )}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 mt-1 text-[10px] text-slate-400">
                          <span className="truncate">
                            {item.strategy_name} · {item.timeframe.toUpperCase()}
                          </span>
                          <span className="font-num text-slate-500 shrink-0">
                            {formatDateTimeInTz(item.exit_time || item.entry_time, timezone)}
                          </span>
                        </div>
                      </button>
                    );
                  })
                ) : (
                  <div className="py-6 text-center text-xs text-slate-500">
                    Kayıtlı işlem bulunamadı.
                  </div>
                )
              ) : filteredSignals.length > 0 ? (
                filteredSignals.map((s) => {
                  const isSelected = Boolean(
                    data?.resolved_kind === 'signal' && sig?.signal_uid === s.signal_uid
                  );
                  return (
                    <button
                      key={s.signal_uid}
                      type="button"
                      onClick={() => onSelectRecord('signal', s.signal_uid)}
                      className={`w-full rounded-lg border px-2.5 py-2 text-left transition ${
                        isSelected
                          ? 'border-blue-500/60 bg-blue-500/10'
                          : 'border-slate-800/70 bg-[#090e18] hover:border-slate-700'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${
                              s.direction === 'BUY'
                                ? 'bg-emerald-500/15 text-emerald-400'
                                : 'bg-rose-500/15 text-rose-400'
                            }`}
                          >
                            {s.direction}
                          </span>
                          <span className="text-xs font-semibold text-white">{s.symbol}</span>
                          <span className="font-num text-[10px] text-blue-300">
                            Skor {s.score}
                          </span>
                        </div>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[9px] font-semibold ${
                            s.status === 'ACTIVE'
                              ? 'bg-cyan-500/15 text-cyan-300'
                              : s.status === 'EXECUTED'
                                ? 'bg-emerald-500/15 text-emerald-300'
                                : 'bg-slate-800 text-slate-400'
                          }`}
                        >
                          {s.status}
                        </span>
                      </div>
                      <div className="flex items-center justify-between gap-2 mt-1 text-[10px] text-slate-400">
                        <span className="truncate">
                          {s.strategy_name} · {s.timeframe.toUpperCase()}
                        </span>
                        <span className="font-num text-slate-500 shrink-0">
                          {formatDateTimeInTz(s.created_at, timezone)}
                        </span>
                      </div>
                    </button>
                  );
                })
              ) : (
                <div className="py-6 text-center text-xs text-slate-500">
                  Geçmiş sinyal kaydı bulunamadı.
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
