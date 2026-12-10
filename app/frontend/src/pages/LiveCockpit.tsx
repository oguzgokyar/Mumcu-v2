import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  CircleDashed,
  Layers,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { ChartCanvas, type LayerVisibility } from '../components/ChartCanvas';
import { DynamicParamsForm } from '../components/DynamicParamsForm';
import { api } from '../services/api';
import type {
  InstrumentItem,
  LiveTick,
  LiveViewResponse,
  StrategyMeta,
} from '../types';
import type { ChartTimezoneId } from '../utils/timezone';

const TIMEFRAMES = ['1m', '5m', '15m', '30m', '1h', '4h', '1d'];

interface Props {
  symbol: string;
  timeframe: string;
  strategyId: string;
  timezone: ChartTimezoneId;
  watchlist: InstrumentItem[];
  strategies: StrategyMeta[];
  liveTicks: Record<string, LiveTick>;
  onSelectSymbol: (sym: string) => void;
  onSelectTimeframe: (tf: string) => void;
  onSelectStrategy: (sid: string) => void;
  onWatchlistChanged: () => void;
  onStrategiesChanged: () => void;
}

export const LiveCockpit: React.FC<Props> = ({
  symbol,
  timeframe,
  strategyId,
  timezone,
  watchlist,
  strategies,
  liveTicks,
  onSelectSymbol,
  onSelectTimeframe,
  onSelectStrategy,
  onWatchlistChanged,
  onStrategiesChanged,
}) => {
  const [data, setData] = useState<LiveViewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showParams, setShowParams] = useState(false);
  const [draftParams, setDraftParams] = useState<Record<string, unknown>>({});
  const [savingParams, setSavingParams] = useState(false);
  const [newSym, setNewSym] = useState('');
  const [layers, setLayers] = useState<LayerVisibility>({
    fvg: true,
    ob: true,
    bos: true,
    swings: false,
    liquidity: true,
  });

  // Blueprint §13: istek generation sayacı + AbortController (son seçim kazanır)
  const genRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const loadView = useCallback(
    async (silent = false, fresh = false) => {
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      const myGen = ++genRef.current;

      if (!silent) setLoading(true);
      setError(null);
      try {
        const res = await api.getLiveView(
          { symbol, timeframe, strategy_id: strategyId, limit: 300, fresh },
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
    [symbol, timeframe, strategyId]
  );

  useEffect(() => {
    loadView();
    const timer = window.setInterval(() => loadView(true), 20000);
    return () => {
      window.clearInterval(timer);
      abortRef.current?.abort();
    };
  }, [loadView]);

  const currentStrat = strategies.find((s) => s.id === strategyId) || strategies[0];

  useEffect(() => {
    if (currentStrat) {
      setDraftParams({ ...currentStrat.defaults, ...currentStrat.current_params });
    }
  }, [currentStrat]);

  const activeTick = liveTicks[symbol] || data?.tick || null;
  const digits = data?.spec.digits ?? 2;

  const handleSaveParams = async () => {
    if (!currentStrat) return;
    setSavingParams(true);
    try {
      await api.updateStrategyParams(currentStrat.id, draftParams);
      onStrategiesChanged();
      await loadView(true);
      setShowParams(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingParams(false);
    }
  };

  const handleAddSymbol = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = newSym.trim().toUpperCase();
    if (!cleaned) return;
    try {
      await api.addWatchlist(cleaned);
      setNewSym('');
      onWatchlistChanged();
      onSelectSymbol(cleaned);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const decision = data?.decision;
  const setupBadge =
    decision?.setup === 'BUY'
      ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
      : decision?.setup === 'SELL'
        ? 'bg-rose-500/15 text-rose-400 border-rose-500/30'
        : 'bg-slate-800/80 text-slate-300 border-slate-700';

  return (
    <div className="flex flex-col gap-3">
      {/* Üst Parite / Hisse Şeridi */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-[#0d1320] px-3 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {watchlist.map((item) => {
            const t = liveTicks[item.symbol];
            const px = t?.mid ?? item.price;
            const active = item.symbol === symbol;
            return (
              <button
                key={item.symbol}
                onClick={() => onSelectSymbol(item.symbol)}
                className={`group inline-flex items-center gap-2 rounded-lg border px-2.5 py-1 text-xs transition ${
                  active
                    ? 'border-blue-500/60 bg-blue-500/15 text-white'
                    : 'border-slate-800 bg-[#090e18] text-slate-300 hover:border-slate-700'
                }`}
              >
                <span className="font-semibold tracking-tight">{item.symbol}</span>
                {px != null && (
                  <span className="font-num text-[11px] text-slate-400">
                    {px.toFixed(item.digits)}
                  </span>
                )}
              </button>
            );
          })}

          <form onSubmit={handleAddSymbol} className="inline-flex items-center gap-1 ml-1">
            <input
              value={newSym}
              onChange={(e) => setNewSym(e.target.value)}
              placeholder="+ Parite / Hisse"
              className="w-28 rounded-lg border border-slate-800 bg-[#070b12] px-2 py-1 text-xs text-slate-200 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
            />
            <button
              type="submit"
              className="rounded-lg border border-slate-800 bg-slate-900 p-1 text-slate-300 hover:border-blue-500 hover:text-white"
              title="İzleme listesine ekle"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </form>
        </div>

        {/* Zaman Dilimi & Yenile */}
        <div className="flex items-center gap-1">
          {TIMEFRAMES.map((tf) => {
            const isRec = currentStrat?.recommended_timeframe === tf;
            return (
              <button
                key={tf}
                onClick={() => onSelectTimeframe(tf)}
                title={isRec ? `${currentStrat?.name} için önerilen zaman dilimi` : undefined}
                className={`relative rounded-md px-2 py-1 text-xs font-medium transition ${
                  timeframe === tf
                    ? 'bg-blue-600 text-white'
                    : isRec
                      ? 'border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20'
                      : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                }`}
              >
                {tf.toUpperCase()}
                {isRec && (
                  <span
                    className={`ml-1 text-[9px] ${timeframe === tf ? 'text-amber-200' : 'text-amber-400'}`}
                  >
                    ★
                  </span>
                )}
              </button>
            );
          })}
          {currentStrat?.recommended_timeframe &&
            timeframe !== currentStrat.recommended_timeframe && (
              <button
                onClick={() => onSelectTimeframe(currentStrat.recommended_timeframe!)}
                className="ml-1 rounded-md border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[10px] font-medium text-amber-300 hover:bg-amber-500/20"
                title="Stratejinin önerilen zaman dilimine dön"
              >
                Önerilen ({currentStrat.recommended_timeframe.toUpperCase()})
              </button>
            )}
          <button
            onClick={() => loadView()}
            className="ml-1 rounded-md border border-slate-800 p-1.5 text-slate-400 hover:text-white"
            title="Yenile"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Ana Alan: Sol %72 Grafik + Sağ %28 Strateji Canlı Takip Paneli */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Grafik Kartı */}
        <div className="lg:col-span-8 xl:col-span-9 flex flex-col rounded-xl border border-slate-800/80 bg-[#0a0f1a] overflow-hidden">
          {/* Grafik Üst Barı: Fiyat + SMC Katman Rozetleri */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 px-3.5 py-2.5">
            <div className="flex items-center gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-sm font-bold text-white">{symbol}</span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-slate-400">
                    {data?.spec.asset_class || 'market'}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {data?.market_context?.data_health?.price_basis || data?.source || ''}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">{data?.spec.name || symbol}</p>
              </div>

              {activeTick && (
                <div
                  key={activeTick.epoch}
                  className={`rounded-lg px-2.5 py-1 ${
                    activeTick.direction > 0
                      ? 'price-flash-up'
                      : activeTick.direction < 0
                        ? 'price-flash-down'
                        : ''
                  }`}
                >
                  <div className="font-num text-lg font-semibold text-white leading-tight">
                    {activeTick.mid.toFixed(digits)}
                  </div>
                  <div className="font-num text-[10px] text-slate-400">
                    Spread: {activeTick.spread_pips.toFixed(1)} pip · {activeTick.source}
                  </div>
                </div>
              )}
            </div>

            {/* SMC Katman Aç/Kapa */}
            <div className="flex flex-wrap items-center gap-1.5">
              <Layers className="h-3.5 w-3.5 text-slate-500 mr-0.5" />
              {(
                [
                  ['fvg', 'FVG', 'border-purple-500/50 bg-purple-500/15 text-purple-300'],
                  ['ob', 'OB', 'border-cyan-500/50 bg-cyan-500/15 text-cyan-300'],
                  ['bos', 'BOS/CHoCH', 'border-emerald-500/50 bg-emerald-500/15 text-emerald-300'],
                  ['liquidity', 'Likidite', 'border-amber-500/50 bg-amber-500/15 text-amber-300'],
                  ['swings', 'Swings', 'border-rose-500/50 bg-rose-500/15 text-rose-300'],
                ] as const
              ).map(([key, label, activeCls]) => (
                <button
                  key={key}
                  onClick={() => setLayers((prev) => ({ ...prev, [key]: !prev[key] }))}
                  className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                    layers[key]
                      ? activeCls
                      : 'border-slate-800 bg-transparent text-slate-500 hover:text-slate-300'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {/* Aktif Strateji Kurulum Özeti Şeridi */}
          {decision && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/70 bg-[#080d17] px-3.5 py-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`rounded border px-2 py-0.5 text-[11px] font-semibold ${setupBadge}`}>
                  {decision.setup === 'NONE'
                    ? decision.stage_code === 'WAIT_ZONE'
                      ? 'RETEST BEKLENİYOR'
                      : decision.stage_code
                    : `${decision.setup} KURULUMU HAZIR`}
                </span>
                <span className="font-medium text-slate-200">{decision.strategy_name}</span>
                <span className="text-slate-400 text-[11px]">— {decision.reason}</span>
              </div>

              <div className="flex flex-wrap items-center gap-3 font-num text-[11px]">
                {decision.zone_bottom != null && decision.zone_top != null && (
                  <span className="text-amber-300">
                    POI: {decision.zone_bottom.toFixed(digits)}–{decision.zone_top.toFixed(digits)}
                  </span>
                )}
                {decision.stop_loss != null && (
                  <span className="text-rose-400">SL: {decision.stop_loss.toFixed(digits)}</span>
                )}
                {decision.take_profit_1 != null && (
                  <span className="text-emerald-400">TP1: {decision.take_profit_1.toFixed(digits)}</span>
                )}
              </div>
            </div>
          )}

          {/* Lightweight Charts Tuvali */}
          <div className="relative flex-1 min-h-[460px]">
            <ChartCanvas
              chartKey={`${symbol}-${timeframe}`}
              bars={data?.bars || []}
              overlays={data?.overlays}
              layers={layers}
              liveTick={activeTick}
              digits={digits}
              timezone={timezone}
              sourceLabel={data?.market_context?.data_health?.price_basis || data?.source}
              onBarRollover={() => loadView(true, true)}
              setupHighlight={
                decision
                  ? {
                      direction: decision.setup,
                      stageCode: decision.stage_code,
                      zoneTop: decision.zone_top,
                      zoneBottom: decision.zone_bottom,
                      entry: decision.entry_price,
                      sl: decision.stop_loss,
                      tp1: decision.take_profit_1,
                      label: decision.strategy_name,
                    }
                  : null
              }
              openPositions={data?.open_positions || []}
              height={480}
            />
          </div>
        </div>

        {/* Sağ Panel: Canlı Strateji Takibi */}
        <div className="lg:col-span-4 xl:col-span-3 flex flex-col gap-3">
          {/* Strateji Seçici + Canlı Durum */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
            <div className="flex items-center justify-between gap-2 mb-2.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                <Activity className="h-3.5 w-3.5 text-blue-400" />
                Canlı Strateji Takibi
              </div>
              <button
                onClick={() => setShowParams((s) => !s)}
                className="inline-flex items-center gap-1 rounded-md border border-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:border-blue-500 hover:text-white"
              >
                <SlidersHorizontal className="h-3 w-3" />
                Ayarlar
              </button>
            </div>

            <select
              value={strategyId}
              onChange={(e) => onSelectStrategy(e.target.value)}
              className="w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-slate-100 focus:border-blue-500 focus:outline-none mb-3"
            >
              {strategies.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} {s.recommended_timeframe ? `[${s.recommended_timeframe.toUpperCase()}]` : ''}
                </option>
              ))}
            </select>

            {showParams && currentStrat && (
              <div className="mb-3 rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-[11px] font-medium text-slate-300">Strateji Parametreleri</span>
                  <button onClick={() => setShowParams(false)} className="text-slate-500 hover:text-white">
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
                <DynamicParamsForm
                  fields={currentStrat.fields}
                  values={draftParams}
                  onChange={setDraftParams}
                  compact
                />
                <button
                  onClick={handleSaveParams}
                  disabled={savingParams}
                  className="mt-2.5 w-full rounded-lg bg-blue-600 py-1.5 text-xs font-medium text-white hover:bg-blue-500 disabled:opacity-50"
                >
                  {savingParams ? 'Kaydediliyor...' : 'Parametreleri Uygula'}
                </button>
              </div>
            )}

            {/* Kurulum Özeti */}
            {decision && (
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className={`rounded-md border px-2 py-0.5 text-xs font-semibold ${setupBadge}`}>
                    {decision.setup === 'NONE' ? decision.stage_code : `${decision.setup} HAZIR`}
                  </span>
                  <span className="font-num text-sm font-bold text-slate-100">
                    {decision.score} <span className="text-[11px] font-normal text-slate-500">/ 100</span>
                  </span>
                </div>

                {/* Skor Barı */}
                <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all ${
                      decision.score >= 70
                        ? 'bg-emerald-500'
                        : decision.score >= 40
                          ? 'bg-amber-500'
                          : 'bg-slate-600'
                    }`}
                    style={{ width: `${Math.min(100, decision.score)}%` }}
                  />
                </div>

                <p className="text-xs text-slate-400 leading-relaxed">{decision.reason}</p>

                {/* SL / TP Seviyeleri */}
                {(decision.stop_loss || decision.take_profit_1) && (
                  <div className="grid grid-cols-2 gap-1.5 pt-1">
                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
                      <div className="text-[10px] text-slate-500">Yapısal SL</div>
                      <div className="font-num text-xs text-rose-400">
                        {decision.stop_loss?.toFixed(digits) ?? '—'}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
                      <div className="text-[10px] text-slate-500">Hedef TP1</div>
                      <div className="font-num text-xs text-emerald-400">
                        {decision.take_profit_1?.toFixed(digits) ?? '—'}
                      </div>
                    </div>
                  </div>
                )}

                {/* Canlı Şart Kontrol Listesi */}
                <div className="pt-1 space-y-1.5">
                  <div className="text-[11px] font-medium text-slate-400">Karar Kontrol Listesi</div>
                  {decision.checklist.map((c, idx) => (
                    <div
                      key={idx}
                      className="flex items-start gap-2 rounded-lg border border-slate-800/60 bg-[#090e18] px-2.5 py-1.5"
                    >
                      {c.ok ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0 mt-0.5" />
                      ) : (
                        <CircleDashed className="h-3.5 w-3.5 text-slate-500 shrink-0 mt-0.5" />
                      )}
                      <div className="min-w-0">
                        <div className="text-[11px] font-medium text-slate-200">{c.step}</div>
                        <div className="text-[10px] text-slate-400 truncate">{c.detail}</div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Piyasa Bağlamı & Veri Kalitesi (Seans, PDH/PDL, DXY SMT, Haberler) */}
          {data?.market_context && (
            <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-200">Piyasa Bağlamı</span>
                <span
                  className={`rounded-md px-2 py-0.5 text-[10px] font-semibold ${
                    data.market_context.session.killzone
                      ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30'
                      : 'bg-slate-800 text-slate-400'
                  }`}
                >
                  {data.market_context.session.label}
                </span>
              </div>

              {data.market_context.prev_day_hl && (
                <div className="grid grid-cols-2 gap-1.5 text-[11px] font-num">
                  <div className="rounded-lg border border-slate-800/70 bg-[#090e18] px-2.5 py-1.5">
                    <div className="text-[10px] font-sans text-slate-500 flex items-center justify-between">
                      <span>PDH</span>
                      {data.market_context.prev_day_hl.pdh_broken && (
                        <span className="text-emerald-400">Kırıldı</span>
                      )}
                    </div>
                    <div className="text-slate-200">
                      {data.market_context.prev_day_hl.pdh.toFixed(digits)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-800/70 bg-[#090e18] px-2.5 py-1.5">
                    <div className="text-[10px] font-sans text-slate-500 flex items-center justify-between">
                      <span>PDL</span>
                      {data.market_context.prev_day_hl.pdl_broken && (
                        <span className="text-rose-400">Kırıldı</span>
                      )}
                    </div>
                    <div className="text-slate-200">
                      {data.market_context.prev_day_hl.pdl.toFixed(digits)}
                    </div>
                  </div>
                </div>
              )}

              {data.market_context.smt && (
                <div className="rounded-lg border border-slate-800/70 bg-[#090e18] px-2.5 py-2">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-slate-400">
                      DXY ({data.market_context.smt.dxy_price})
                    </span>
                    <span
                      className={`font-semibold ${
                        data.market_context.smt.signal === 'BULLISH_SMT'
                          ? 'text-emerald-400'
                          : data.market_context.smt.signal === 'BEARISH_SMT'
                            ? 'text-rose-400'
                            : 'text-slate-400'
                      }`}
                    >
                      {data.market_context.smt.signal}
                    </span>
                  </div>
                  <div className="text-[10px] text-slate-500 mt-0.5">
                    {data.market_context.smt.summary}
                  </div>
                </div>
              )}

              {data.market_context.news_blackout.active ? (
                <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-300">
                  {data.market_context.news_blackout.reason}
                </div>
              ) : data.market_context.upcoming_news.length > 0 ? (
                <div className="rounded-lg border border-slate-800/70 bg-[#090e18] px-2.5 py-1.5">
                  <div className="text-[10px] text-slate-500 mb-1">Yaklaşan Yüksek Etkili Haber</div>
                  <div className="text-[11px] text-slate-200 truncate">
                    {data.market_context.upcoming_news[0].currency} · {data.market_context.upcoming_news[0].title}
                  </div>
                  <div className="font-num text-[10px] text-amber-400">
                    {data.market_context.upcoming_news[0].minutes_to_event >= 0
                      ? `${Math.floor(data.market_context.upcoming_news[0].minutes_to_event / 60)}s ${data.market_context.upcoming_news[0].minutes_to_event % 60}dk sonra`
                      : 'Az önce açıklandı'}
                  </div>
                </div>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-slate-500 pt-1 border-t border-slate-800/60 font-num">
                <span>Hacim: %{data.market_context.data_health.volume_coverage_pct}</span>
                <span>Spread: {data.market_context.estimated_spread_pips}p</span>
                <span>Haber: {data.market_context.data_health.news_ready ? 'TV Aktif' : 'Bekliyor'}</span>
              </div>
            </div>
          )}

          {/* Bu Semboldeki Tüm Stratejiler */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
            <div className="text-xs font-semibold text-slate-200 mb-2">
              {symbol} · Tüm Stratejiler
            </div>
            <div className="space-y-1.5">
              {(data?.all_decisions || []).map((d) => (
                <button
                  key={d.strategy_id}
                  onClick={() => onSelectStrategy(d.strategy_id)}
                  className={`w-full flex items-center justify-between rounded-lg border px-2.5 py-2 text-left transition ${
                    d.strategy_id === strategyId
                      ? 'border-blue-500/50 bg-blue-500/10'
                      : 'border-slate-800/70 bg-[#090e18] hover:border-slate-700'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-slate-200 truncate">{d.strategy_name}</div>
                    <div className="text-[10px] text-slate-500 truncate">{d.stage_code}</div>
                  </div>
                  <span
                    className={`font-num text-xs font-semibold px-2 py-0.5 rounded ${
                      d.setup === 'BUY'
                        ? 'bg-emerald-500/15 text-emerald-400'
                        : d.setup === 'SELL'
                          ? 'bg-rose-500/15 text-rose-400'
                          : 'bg-slate-800 text-slate-400'
                    }`}
                  >
                    {d.setup === 'NONE' ? d.score : `${d.setup} ${d.score}`}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
