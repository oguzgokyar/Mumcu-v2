import React, { useCallback, useEffect, useState } from 'react';
import {
  BarChart3,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Database,
  Download,
  Play,
  Upload,
} from 'lucide-react';
import { ChartCanvas } from '../components/ChartCanvas';
import { DynamicParamsForm } from '../components/DynamicParamsForm';
import { EquityChart } from '../components/EquityChart';
import { api } from '../services/api';
import type {
  BacktestRunResult,
  BacktestStrategyResult,
  BacktestTrade,
  BarData,
  GlobalSettings,
  HistoricalArchiveStatus,
  InstrumentItem,
  SmcOverlays,
  StrategyMeta,
} from '../types';
import {
  formatDateTimeInTz,
  formatTimeInTz,
  getTimezoneShortLabel,
  type ChartTimezoneId,
} from '../utils/timezone';

const DURATION_PRESETS: Array<{ label: string; years: number }> = [
  { label: '3 Ay', years: 0.25 },
  { label: '6 Ay', years: 0.5 },
  { label: '1 Yıl', years: 1 },
  { label: '2 Yıl', years: 2 },
  { label: '4 Yıl', years: 4 },
];

interface Props {
  watchlist: InstrumentItem[];
  strategies: StrategyMeta[];
  globalSettings?: GlobalSettings | null;
  timezone: ChartTimezoneId;
}

export const BacktestStudio: React.FC<Props> = ({
  watchlist,
  strategies,
  globalSettings,
  timezone,
}) => {
  const [symbol, setSymbol] = useState('XAUUSD');
  const [timeframeMode, setTimeframeMode] = useState<'strategy_default' | 'fixed'>('strategy_default');
  const [timeframe, setTimeframe] = useState('1h');
  const [source, setSource] = useState<'archive' | 'auto' | 'biquote' | 'yahoo' | 'csv'>('archive');
  const [candleAlign, setCandleAlign] = useState<'ny_close' | 'utc'>('ny_close');
  const [years, setYears] = useState<number>(4);
  const [csvFiles, setCsvFiles] = useState<Array<{ name: string; path: string }>>([]);
  const [csvName, setCsvName] = useState<string>('');
  const [limit, setLimit] = useState(500);
  const [initialBalance, setInitialBalance] = useState(50000);
  const [riskPct, setRiskPct] = useState(1.0);
  const [tpR, setTpR] = useState(2.0);
  const [commissionBps, setCommissionBps] = useState(0.35);
  const [selectedStrategies, setSelectedStrategies] = useState<string[]>(
    strategies.map((s) => s.id)
  );
  const [paramMap, setParamMap] = useState<Record<string, Record<string, unknown>>>({});
  const [activeParamTab, setActiveParamTab] = useState<string>(strategies[0]?.id || '');

  const [archiveStatus, setArchiveStatus] = useState<HistoricalArchiveStatus | null>(null);
  const [syncingArchive, setSyncingArchive] = useState(false);
  const [useDynamicSpread, setUseDynamicSpread] = useState(true);
  const [useNewsShield, setUseNewsShield] = useState(true);
  const [killzoneOnly, setKillzoneOnly] = useState(false);
  const [newsEventsCount, setNewsEventsCount] = useState<number>(0);
  const [syncingNews, setSyncingNews] = useState(false);

  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<BacktestRunResult | null>(null);
  const [activeResultStrat, setActiveResultStrat] = useState<string>('');
  const [chartBars, setChartBars] = useState<BarData[]>([]);
  const [chartOverlays, setChartOverlays] = useState<SmcOverlays | null>(null);
  const [chartWindowKey, setChartWindowKey] = useState<string>('');
  const [selectedTrade, setSelectedTrade] = useState<BacktestTrade | null>(null);
  const [showAllTrades, setShowAllTrades] = useState(false);
  const [history, setHistory] = useState<
    Array<{ id: string; created_at: string; symbol: string; timeframe: string; source: string; strategies: string[] }>
  >([]);

  useEffect(() => {
    if (!globalSettings) return;
    setInitialBalance(globalSettings.initial_balance);
    setRiskPct(globalSettings.risk_pct);
    setTpR(globalSettings.tp_r_multiple);
    setCommissionBps(globalSettings.commission_bps);
    setUseDynamicSpread(globalSettings.use_dynamic_spread);
    setUseNewsShield(globalSettings.shields.news_guard_enabled);
    setKillzoneOnly(globalSettings.killzone_only);
  }, [globalSettings]);

  useEffect(() => {
    if (strategies.length > 0) {
      setSelectedStrategies((prev) => {
        const valid = prev.filter((id) => strategies.some((s) => s.id === id));
        return valid.length > 0 ? valid : strategies.map((s) => s.id);
      });
      setActiveParamTab((prev) =>
        strategies.some((s) => s.id === prev) ? prev : strategies[0].id
      );
    }
    const nextParams: Record<string, Record<string, unknown>> = {};
    for (const s of strategies) {
      nextParams[s.id] = { ...s.defaults, ...s.current_params };
    }
    setParamMap(nextParams);
  }, [strategies]);

  const refreshArchiveStatus = useCallback(async (sym: string) => {
    try {
      const res = await api.getHistoricalStatus(sym);
      setArchiveStatus(res.items[0] || null);
    } catch {
      setArchiveStatus(null);
    }
  }, []);

  useEffect(() => {
    refreshArchiveStatus(symbol);
  }, [symbol, refreshArchiveStatus]);

  useEffect(() => {
    api.listCsvFiles().then((r) => {
      setCsvFiles(r.files);
      if (r.files.length > 0 && !csvName) setCsvName(r.files[0].name);
    });
    api.listBacktestRuns().then((r) => setHistory(r.runs));
    api.getNewsStatus().then((r) => setNewsEventsCount(r.status.events_count)).catch(() => {});
  }, []);

  const toggleStrat = (sid: string) => {
    setSelectedStrategies((prev) => {
      const exists = prev.includes(sid);
      const next = exists ? prev.filter((x) => x !== sid) : [...prev, sid];
      return next.length > 0 ? next : [sid];
    });
    setActiveParamTab(sid);
  };

  const handleSyncArchive = async (force = false) => {
    setSyncingArchive(true);
    setError(null);
    try {
      const res = await api.syncHistorical(symbol, 4, force);
      setArchiveStatus(res.status);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSyncingArchive(false);
    }
  };

  const applyStrategyChart = useCallback(
    (runRes: BacktestRunResult, stratRes?: BacktestStrategyResult | null) => {
      const targetStrat = stratRes || runRes.results[0] || null;
      setActiveResultStrat(targetStrat?.strategy_id || '');
      const tfKey = targetStrat?.timeframe || runRes.primary_timeframe || runRes.timeframe;
      const tfChart = runRes.timeframe_charts?.[tfKey];
      setChartBars(tfChart?.bars || runRes.bars);
      setChartOverlays(tfChart?.overlays || runRes.overlays);
      setChartWindowKey(`${runRes.run_id}-${tfKey}-tail`);
      if (targetStrat && targetStrat.trades.length > 0) {
        setSelectedTrade(targetStrat.trades[targetStrat.trades.length - 1]);
      } else {
        setSelectedTrade(null);
      }
    },
    []
  );

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    setSelectedTrade(null);
    try {
      const res = await api.runBacktest({
        symbol,
        timeframe: timeframeMode === 'strategy_default' ? 'auto' : timeframe,
        timeframe_mode: timeframeMode,
        strategy_ids: selectedStrategies,
        strategy_params: paramMap,
        source,
        years,
        csv_name: source === 'csv' ? csvName || undefined : undefined,
        limit,
        initial_balance: initialBalance,
        risk_pct: riskPct,
        tp_r_multiple: tpR,
        commission_bps: commissionBps,
        use_dynamic_spread: useDynamicSpread,
        use_news_shield: useNewsShield,
        killzone_only: killzoneOnly,
        candle_align: candleAlign,
      });
      setResult(res);
      applyStrategyChart(res, res.results[0]);
      refreshArchiveStatus(symbol);
      const hist = await api.listBacktestRuns();
      setHistory(hist.runs);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  };

  const handleSelectTrade = async (trade: BacktestTrade) => {
    setSelectedTrade(trade);
    if (!result) return;
    const stratObj =
      result.results.find((r) => r.strategy_id === (activeResultStrat || trade.strategy_id)) ||
      result.results[0];
    const targetTf = stratObj?.timeframe || result.primary_timeframe || result.timeframe;
    const minT = chartBars.length > 0 ? chartBars[0].time : Infinity;
    const maxT = chartBars.length > 0 ? chartBars[chartBars.length - 1].time : -Infinity;
    if (trade.entry_time >= minT && trade.exit_time <= maxT) {
      return;
    }
    try {
      const mid = Math.floor((trade.entry_time + trade.exit_time) / 2);
      const win = await api.getBacktestBarsWindow(
        result.symbol,
        targetTf,
        mid,
        result.data_health?.candle_align
      );
      if (win.bars.length > 0) {
        setChartBars(win.bars);
        setChartOverlays(win.overlays);
        setChartWindowKey(`${result.run_id}-${targetTf}-t${trade.id}`);
      }
    } catch {
      // ignore fallback
    }
  };

  const handleUploadCsv = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (!f) return;
    try {
      const res = await api.uploadCsv(f);
      const files = await api.listCsvFiles();
      setCsvFiles(files.files);
      setCsvName(res.name);
      setSource('csv');
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const selectedRes =
    result?.results.find((r) => r.strategy_id === activeResultStrat) || result?.results[0] || null;
  const activeStratMeta = strategies.find((s) => s.id === activeParamTab) || strategies[0];

  const symbolOptions = Array.from(
    new Set(['XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'NAS100', ...watchlist.map((w) => w.symbol)])
  );

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Sol: Backtest Yapılandırma Paneli */}
      <div className="lg:col-span-4 xl:col-span-3 flex flex-col gap-3">
        <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-white">
            <BarChart3 className="h-4 w-4 text-blue-400" />
            4 Yıllık Backtest Stüdyosu
          </div>

          <div className="space-y-2">
            <div>
              <label className="text-[11px] text-slate-400">Sembol</label>
              <select
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
              >
                {symbolOptions.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <div className="text-[11px] text-slate-400 mb-1">Zaman Dilimi Modu</div>
              <div className="grid grid-cols-2 gap-1">
                <button
                  type="button"
                  onClick={() => setTimeframeMode('strategy_default')}
                  className={`rounded-md border py-1 text-[11px] font-medium transition ${
                    timeframeMode === 'strategy_default'
                      ? 'border-blue-500/60 bg-blue-600 text-white'
                      : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                  }`}
                  title="Her strateji Stratejiler sayfasındaki kendi varsayılan saatinde simüle edilir"
                >
                  Strateji Varsayılanı
                </button>
                <button
                  type="button"
                  onClick={() => setTimeframeMode('fixed')}
                  className={`rounded-md border py-1 text-[11px] font-medium transition ${
                    timeframeMode === 'fixed'
                      ? 'border-blue-500/60 bg-blue-600 text-white'
                      : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                  }`}
                  title="Tüm seçili stratejileri tek bir sabit zaman diliminde kıyasla"
                >
                  Sabit Periyot
                </button>
              </div>
              {timeframeMode === 'fixed' ? (
                <select
                  value={timeframe}
                  onChange={(e) => setTimeframe(e.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                >
                  {['15m', '30m', '1h', '4h', '1d'].map((tf) => (
                    <option key={tf} value={tf}>
                      {tf.toUpperCase()}
                    </option>
                  ))}
                </select>
              ) : (
                <div className="mt-1.5 rounded-md border border-blue-500/25 bg-blue-500/5 px-2.5 py-1.5 text-[10px] text-blue-200/90">
                  Her strateji kendi varsayılan saatinde koşar:{' '}
                  <span className="font-num font-semibold text-blue-300">
                    {Array.from(
                      new Set(
                        strategies
                          .filter((s) => selectedStrategies.includes(s.id))
                          .map((s) => (s.default_timeframe || s.recommended_timeframe || '1h').toUpperCase())
                      )
                    ).join(' · ') || '—'}
                  </span>
                </div>
              )}
            </div>
          </div>

          <div>
            <label className="text-[11px] text-slate-400">Veri Kaynağı</label>
            <select
              value={source}
              onChange={(e) => {
                const next = e.target.value as 'archive' | 'auto' | 'biquote' | 'yahoo' | 'csv';
                setSource(next);
                if (next === 'csv' && csvName.toUpperCase().includes('EURUSD')) {
                  setSymbol('EURUSD');
                }
              }}
              className="mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
            >
              <option value="archive">Tarihsel Arşiv (4 Yıl · HistData + Biquote)</option>
              <option value="auto">Canlı Geçmiş (Hızlı)</option>
              <option value="csv">Yerel CSV Dosyası</option>
            </select>
          </div>

          {/* 4 Yıllık Arşiv Durum Kartı & Süre Çipleri */}
          {source === 'archive' && (
            <div className="space-y-2.5">
              <div>
                <div className="text-[11px] text-slate-400 mb-1">Test Dönemi</div>
                <div className="grid grid-cols-5 gap-1">
                  {DURATION_PRESETS.map((p) => (
                    <button
                      key={p.label}
                      type="button"
                      onClick={() => setYears(p.years)}
                      className={`rounded-md border py-1 text-[11px] font-medium transition ${
                        years === p.years
                          ? 'border-blue-500/60 bg-blue-600 text-white'
                          : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <div className="text-[11px] text-slate-400 mb-1">4H / 1D Mum Hizalama</div>
                <div className="grid grid-cols-2 gap-1">
                  <button
                    type="button"
                    onClick={() => setCandleAlign('ny_close')}
                    className={`rounded-md border py-1 text-[11px] font-medium transition ${
                      candleAlign === 'ny_close'
                        ? 'border-blue-500/60 bg-blue-600 text-white'
                        : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                    }`}
                    title="TradingView Forex/Altın standardı (17:00 NY gün kapanışı, Pazar cüce mumu yok)"
                  >
                    NY Close (TV)
                  </button>
                  <button
                    type="button"
                    onClick={() => setCandleAlign('utc')}
                    className={`rounded-md border py-1 text-[11px] font-medium transition ${
                      candleAlign === 'utc'
                        ? 'border-blue-500/60 bg-blue-600 text-white'
                        : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                    }`}
                    title="00:00 UTC gece yarısı hizalı mumlar"
                  >
                    UTC 00:00
                  </button>
                </div>
              </div>

              <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-slate-200">
                    <Database className="h-3.5 w-3.5 text-cyan-400" />
                    {symbol} Arşivi
                  </span>
                  {archiveStatus?.ready ? (
                    <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-400">
                      <CheckCircle2 className="h-3 w-3" />
                      {archiveStatus.coverage_years} Yıl Hazır
                    </span>
                  ) : (
                    <span className="text-[10px] text-amber-400">İndirilmedi</span>
                  )}
                </div>

                {archiveStatus?.ready && (
                  <div className="font-num text-[10px] text-slate-400">
                    {archiveStatus.start_date?.slice(0, 10)} → {archiveStatus.end_date?.slice(0, 10)} ·{' '}
                    {(archiveStatus.bars_m1 / 1000).toFixed(0)}K kayıt ({archiveStatus.size_mb} MB)
                  </div>
                )}

                <button
                  type="button"
                  onClick={() => handleSyncArchive(false)}
                  disabled={syncingArchive}
                  className="w-full inline-flex items-center justify-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 py-1 text-[11px] text-slate-200 hover:border-cyan-500 disabled:opacity-50"
                >
                  <Download className={`h-3 w-3 ${syncingArchive ? 'animate-bounce' : ''}`} />
                  {syncingArchive
                    ? '4 Yıllık Arşiv İndiriliyor...'
                    : archiveStatus?.ready
                      ? 'Eksik Ayları Güncelle'
                      : '4 Yıllık Arşivi İndir (Parquet)'}
                </button>
              </div>
            </div>
          )}

          {source === 'csv' && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="text-[11px] text-slate-400">CSV Dosyası</label>
                <label className="inline-flex items-center gap-1 text-[11px] text-blue-400 hover:text-blue-300 cursor-pointer">
                  <Upload className="h-3 w-3" />
                  Yükle
                  <input type="file" accept=".csv" onChange={handleUploadCsv} className="hidden" />
                </label>
              </div>
              <select
                value={csvName}
                onChange={(e) => setCsvName(e.target.value)}
                className="w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
              >
                {csvFiles.map((f) => (
                  <option key={f.name} value={f.name}>
                    {f.name}
                  </option>
                ))}
              </select>
            </div>
          )}

          {source !== 'archive' && (
            <div>
              <label className="text-[11px] text-slate-400">Mum Sayısı</label>
              <input
                type="number"
                min={120}
                max={10000}
                step={100}
                value={limit}
                onChange={(e) => setLimit(parseInt(e.target.value, 10) || 500)}
                className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
              />
            </div>
          )}

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-[10px] text-slate-400">Kasa ($)</label>
              <input
                type="number"
                value={initialBalance}
                onChange={(e) => setInitialBalance(parseFloat(e.target.value) || 50000)}
                className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="text-[10px] text-slate-400">Risk (%)</label>
              <input
                type="number"
                step={0.1}
                value={riskPct}
                onChange={(e) => setRiskPct(parseFloat(e.target.value) || 1)}
                className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="text-[10px] text-slate-400">Hedef R:R</label>
              <input
                type="number"
                step={0.25}
                value={tpR}
                onChange={(e) => setTpR(parseFloat(e.target.value) || 2)}
                className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2 py-1.5 text-xs text-white"
              />
            </div>
            <div>
              <label className="text-[10px] text-slate-400" title="Gerçek ECN ~0.35 bps (~7$/lot), 0 = komisyonsuz">
                Komisyon (bps)
              </label>
              <input
                type="number"
                step={0.05}
                min={0}
                max={20}
                value={commissionBps}
                onChange={(e) => {
                  const v = parseFloat(e.target.value);
                  if (!Number.isNaN(v) && v >= 0) setCommissionBps(v);
                }}
                className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2 py-1.5 text-xs text-white"
              />
            </div>
          </div>

          {/* Gerçekçilik & Kalkan Filtreleri */}
          <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5 space-y-2">
            <div className="text-[11px] font-medium text-slate-300">Veri Gerçekçiliği & Kalkanlar</div>
            <label className="flex items-center justify-between text-[11px] text-slate-300 cursor-pointer">
              <span>Dinamik Seans Spread&apos;i</span>
              <input
                type="checkbox"
                checked={useDynamicSpread}
                onChange={(e) => setUseDynamicSpread(e.target.checked)}
                className="accent-blue-500"
              />
            </label>
            <label className="flex items-center justify-between text-[11px] text-slate-300 cursor-pointer">
              <span>4Y Haber Kalkanı ({newsEventsCount > 0 ? `${newsEventsCount} olay` : 'TV'})</span>
              <input
                type="checkbox"
                checked={useNewsShield}
                onChange={(e) => setUseNewsShield(e.target.checked)}
                className="accent-blue-500"
              />
            </label>
            <label className="flex items-center justify-between text-[11px] text-slate-300 cursor-pointer">
              <span>Sadece ICT Killzone (LDN/NY)</span>
              <input
                type="checkbox"
                checked={killzoneOnly}
                onChange={(e) => setKillzoneOnly(e.target.checked)}
                className="accent-blue-500"
              />
            </label>
            {newsEventsCount < 100 && (
              <button
                type="button"
                disabled={syncingNews}
                onClick={async () => {
                  setSyncingNews(true);
                  try {
                    const r = await api.syncHistoricalNews(4);
                    setNewsEventsCount(r.status.events_count);
                  } finally {
                    setSyncingNews(false);
                  }
                }}
                className="w-full rounded border border-slate-700 py-1 text-[10px] text-cyan-300 hover:border-cyan-500 disabled:opacity-50"
              >
                {syncingNews ? 'Haber Arşivi İndiriliyor...' : '4 Yıllık Haber Takvimini İndir'}
              </button>
            )}
          </div>

          {/* Çoklu Strateji Seçimi */}
          <div>
            <div className="text-[11px] text-slate-400 mb-1.5">Karşılaştırılacak Stratejiler</div>
            <div className="space-y-1.5">
              {strategies.map((s) => {
                const effTf = (s.default_timeframe || s.recommended_timeframe || '1h').toUpperCase();
                return (
                  <label
                    key={s.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#090e18] px-2.5 py-1.5 text-xs cursor-pointer"
                  >
                    <span className="text-slate-200 truncate">{s.name}</span>
                    <span className="inline-flex items-center gap-1.5 shrink-0">
                      <span className="font-num rounded bg-slate-800/90 border border-slate-700/70 px-1.5 py-0.5 text-[10px] text-cyan-300">
                        {timeframeMode === 'strategy_default' ? effTf : timeframe.toUpperCase()}
                      </span>
                      <input
                        type="checkbox"
                        checked={selectedStrategies.includes(s.id)}
                        onChange={() => toggleStrat(s.id)}
                        className="accent-blue-500"
                      />
                    </span>
                  </label>
                );
              })}
            </div>
          </div>

          {/* Dinamik Strateji Parametre Formu */}
          {activeStratMeta && (
            <div className="border-t border-slate-800 pt-3">
              <div className="flex flex-wrap gap-1 mb-2">
                {strategies
                  .filter((s) => selectedStrategies.includes(s.id))
                  .map((s) => (
                    <button
                      key={s.id}
                      onClick={() => setActiveParamTab(s.id)}
                      className={`rounded px-2 py-0.5 text-[10px] ${
                        activeParamTab === s.id
                          ? 'bg-blue-500/20 text-blue-300 border border-blue-500/40'
                          : 'text-slate-400 hover:text-white'
                      }`}
                    >
                      {s.name.split(' ')[0]}
                    </button>
                  ))}
              </div>
              <DynamicParamsForm
                fields={activeStratMeta.fields}
                values={paramMap[activeStratMeta.id] || activeStratMeta.defaults}
                onChange={(next) => setParamMap((prev) => ({ ...prev, [activeStratMeta.id]: next }))}
                compact
              />
            </div>
          )}

          <button
            onClick={handleRun}
            disabled={running || syncingArchive}
            className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-blue-600 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {running ? '4 Yıllık Simülasyon Çalışıyor...' : 'Backtest Başlat'}
          </button>
        </div>

        {/* Geçmiş Koşular */}
        {history.length > 0 && (
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
            <div className="text-xs font-semibold text-slate-300 mb-2">Son Koşular</div>
            <div className="space-y-1.5 max-h-56 overflow-y-auto">
              {history.slice(0, 8).map((h) => (
                <button
                  key={h.id}
                  onClick={async () => {
                    const loaded = await api.getBacktestRun(h.id);
                    setResult(loaded);
                    applyStrategyChart(loaded, loaded.results[0]);
                  }}
                  className="w-full rounded-lg border border-slate-800/70 bg-[#090e18] px-2.5 py-1.5 text-left hover:border-blue-500/50"
                >
                  <div className="flex items-center justify-between text-xs text-slate-200">
                    <span className="font-semibold">
                      {h.symbol} · {h.timeframe === 'auto' ? 'OTO TF' : h.timeframe.toUpperCase()}
                    </span>
                    <span className="text-[10px] text-slate-500">{h.source}</span>
                  </div>
                  <div className="text-[10px] text-slate-500">
                    {h.strategies.length} strateji · {formatTimeInTz(h.created_at, timezone)}
                  </div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Sağ: Karşılaştırma Tablosu + Equity Curve + Yıllık Kırılım + Grafik + İşlemler */}
      <div className="lg:col-span-8 xl:col-span-9 flex flex-col gap-4">
        {error && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
            {error}
          </div>
        )}

        {!result ? (
          <div className="rounded-xl border border-dashed border-slate-800 bg-[#0d1320]/50 p-14 text-center">
            <BarChart3 className="h-8 w-8 text-slate-600 mx-auto mb-3" />
            <div className="text-sm font-medium text-slate-300">
              4 Yıllık Sıfır Look-Ahead Çoklu Strateji Backtest Laboratuvarı
            </div>
            <p className="text-xs text-slate-500 mt-1 max-w-lg mx-auto">
              HistData kurumsal M1 + Biquote birleşik Parquet arşiviyle XAUUSD, EURUSD ve diğer enstrümanlarda tam 4 yıllık (2022–2026) backtest çalıştırıp tüm SMC stratejilerini yan yana karşılaştırın.
            </p>
          </div>
        ) : (
          <>
            {/* Çoklu Strateji Karşılaştırma Tablosu */}
            <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 overflow-x-auto">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
                    Strateji Karşılaştırması · {result.symbol} (
                    {result.timeframe === 'auto'
                      ? `Strateji Varsayılanı: ${(result.timeframes_used || []).map((t) => t.toUpperCase()).join(' / ')}`
                      : result.timeframe.toUpperCase()}
                    )
                  </h3>
                  <p className="font-num text-[11px] text-slate-400 mt-0.5">
                    {(selectedRes?.start_time || result.start_time).slice(0, 10)} →{' '}
                    {(selectedRes?.end_time || result.end_time).slice(0, 10)} (
                    {selectedRes?.coverage_years ?? result.coverage_years ?? 0} yıl ·{' '}
                    {(selectedRes?.bars_count ?? result.bars_count).toLocaleString('tr-TR')}{' '}
                    {(selectedRes?.timeframe || result.primary_timeframe || result.timeframe).toUpperCase()} mum
                    {selectedRes?.warmup_bars ? ` + ${selectedRes.warmup_bars} ısınma` : ''} · {result.source})
                  </p>
                </div>
                {result.data_health && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-num">
                    {result.data_health.price_basis && (
                      <span className="rounded bg-slate-800 border border-slate-700 px-2 py-0.5 text-slate-300">
                        {result.data_health.price_basis}
                      </span>
                    )}
                    {result.data_health.candle_align && (
                      <span className="rounded bg-cyan-500/10 border border-cyan-500/30 px-2 py-0.5 text-cyan-300">
                        {result.data_health.candle_align === 'ny_close' ? 'NY Close (TV)' : 'UTC 00:00'}
                      </span>
                    )}
                    <span className="rounded bg-emerald-500/10 border border-emerald-500/30 px-2 py-0.5 text-emerald-300">
                      Hacim %{result.data_health.volume_coverage_pct}
                    </span>
                    <span className="rounded bg-blue-500/10 border border-blue-500/30 px-2 py-0.5 text-blue-300">
                      {result.data_health.spread_mode === 'dynamic_session_spread'
                        ? `Dinamik Spread (${selectedRes?.shield_stats?.avg_spread_pips ?? '-'}p)`
                        : 'Sabit Slippage'}
                    </span>
                    {result.data_health.news_shield_active && (
                      <span className="rounded bg-amber-500/10 border border-amber-500/30 px-2 py-0.5 text-amber-300">
                        Haber Kalkanı ({selectedRes?.shield_stats?.blocked_by_news ?? 0} blok)
                      </span>
                    )}
                  </div>
                )}
              </div>

              {result.timeframe_note && (
                <div className="mb-3 rounded-lg border border-blue-500/35 bg-blue-500/10 px-3 py-1.5 text-[11px] text-blue-200">
                  {result.timeframe_note}
                </div>
              )}

              {result.data_health?.gap_warning && (
                <div className="mb-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-300">
                  {result.data_health.gap_warning}
                </div>
              )}

              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                    <th className="py-2 pr-3">Strateji</th>
                    <th className="py-2 pr-3 text-right">Net Kâr</th>
                    <th className="py-2 pr-3 text-right">Brüt / Komisyon</th>
                    <th className="py-2 pr-3 text-right">İşlem</th>
                    <th className="py-2 pr-3 text-right">Win Rate</th>
                    <th className="py-2 pr-3 text-right">Ort. Kâr / Zarar</th>
                    <th className="py-2 pr-3 text-right">PF</th>
                    <th className="py-2 pr-3 text-right">Max DD</th>
                    <th className="py-2 text-right">Ort. R</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-num">
                  {result.comparison.map((row) => (
                    <tr
                      key={row.strategy_id}
                      onClick={() => {
                        const found = result.results.find((x) => x.strategy_id === row.strategy_id);
                        applyStrategyChart(result, found);
                      }}
                      className={`cursor-pointer transition ${
                        activeResultStrat === row.strategy_id ? 'bg-blue-500/10' : 'hover:bg-slate-800/30'
                      }`}
                    >
                      <td className="py-2.5 pr-3 font-sans font-medium text-white">
                        <div className="flex items-center gap-1.5">
                          <span>{row.strategy_name}</span>
                          {row.timeframe && (
                            <span className="font-num rounded bg-cyan-500/10 border border-cyan-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
                              {row.timeframe.toUpperCase()}
                            </span>
                          )}
                        </div>
                        {row.warning && (
                          <div className="text-[10px] font-normal text-amber-400 mt-0.5">{row.warning}</div>
                        )}
                      </td>
                      <td
                        className={`py-2.5 pr-3 text-right font-semibold ${
                          row.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        <div>
                          {row.net_pnl >= 0 ? '+' : ''}${row.net_pnl.toFixed(2)}
                        </div>
                        <div className="text-[10px] font-normal opacity-80">
                          {row.net_return_pct >= 0 ? '+' : ''}
                          {row.net_return_pct.toFixed(2)}%
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 text-right text-[11px]">
                        <div className={(row.gross_pnl ?? row.net_pnl) >= 0 ? 'text-slate-200' : 'text-rose-300'}>
                          {(row.gross_pnl ?? row.net_pnl) >= 0 ? '+' : ''}${(row.gross_pnl ?? row.net_pnl).toFixed(0)}
                        </div>
                        <div className="text-[10px] text-slate-500">
                          -${(row.total_fees ?? 0).toFixed(0)} fee
                        </div>
                      </td>
                      <td className="py-2.5 pr-3 text-right text-slate-300">{row.total_trades}</td>
                      <td className="py-2.5 pr-3 text-right text-blue-300">{row.win_rate_pct.toFixed(1)}%</td>
                      <td className="py-2.5 pr-3 text-right text-[11px]">
                        <span className="text-emerald-400">+{row.avg_win_r?.toFixed(2) ?? '-'}R</span>
                        <span className="text-slate-600"> / </span>
                        <span className="text-rose-400">{row.avg_loss_r?.toFixed(2) ?? '-'}R</span>
                        <div className="text-[10px] text-slate-500">Payoff {row.payoff_ratio?.toFixed(2) ?? '-'}x</div>
                      </td>
                      <td className="py-2.5 pr-3 text-right text-slate-200">{row.profit_factor.toFixed(2)}</td>
                      <td className="py-2.5 pr-3 text-right text-amber-400">-{row.max_drawdown_pct.toFixed(2)}%</td>
                      <td className="py-2.5 text-right text-slate-200">{row.avg_r.toFixed(2)}R</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Equity Curve */}
            <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4">
              <div className="text-xs font-semibold text-slate-200 mb-2">
                Tam Dönem Bakiye Eğrisi (Equity Curve)
              </div>
              <EquityChart results={result.results} height={240} timezone={timezone} />
            </div>

            {/* Yıllık Kırılım Tablosu */}
            {selectedRes && selectedRes.yearly_breakdown && selectedRes.yearly_breakdown.length > 0 && (
              <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 overflow-x-auto">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-2.5">
                  Yıllık Performans Kırılımı — {selectedRes.strategy_name}
                </h3>
                <table className="w-full text-left text-xs font-num">
                  <thead>
                    <tr className="border-b border-slate-800 text-[11px] font-sans text-slate-400">
                      <th className="py-2 pr-3">Yıl</th>
                      <th className="py-2 pr-3 text-right">İşlem</th>
                      <th className="py-2 pr-3 text-right">Kazanan</th>
                      <th className="py-2 pr-3 text-right">Win Rate</th>
                      <th className="py-2 pr-3 text-right">Profit Factor</th>
                      <th className="py-2 pr-3 text-right">Ort. R</th>
                      <th className="py-2 pr-3 text-right">Getiri %</th>
                      <th className="py-2 text-right">Net PnL</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/50">
                    {selectedRes.yearly_breakdown.map((y) => (
                      <tr key={y.year}>
                        <td className="py-2 pr-3 font-semibold text-white">{y.year}</td>
                        <td className="py-2 pr-3 text-right text-slate-300">{y.trades}</td>
                        <td className="py-2 pr-3 text-right text-slate-400">{y.wins}</td>
                        <td className="py-2 pr-3 text-right text-blue-300">{y.win_rate_pct.toFixed(1)}%</td>
                        <td className="py-2 pr-3 text-right text-slate-200">{y.profit_factor.toFixed(2)}</td>
                        <td className="py-2 pr-3 text-right text-slate-200">{y.avg_r.toFixed(2)}R</td>
                        <td
                          className={`py-2 pr-3 text-right ${
                            y.return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                          }`}
                        >
                          {y.return_pct >= 0 ? '+' : ''}
                          {y.return_pct.toFixed(2)}%
                        </td>
                        <td
                          className={`py-2 text-right font-semibold ${
                            y.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                          }`}
                        >
                          {y.net_pnl >= 0 ? '+' : ''}${y.net_pnl.toFixed(2)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* Seçili Strateji Grafik & İşlem Geçmişi */}
            {selectedRes && (() => {
              const tradesList = selectedRes.trades;
              const selIdx = selectedTrade
                ? tradesList.findIndex((t) => t.id === selectedTrade.id)
                : tradesList.length - 1;
              const currentTr = selIdx >= 0 ? tradesList[selIdx] : null;
              const digits = result.symbol === 'EURUSD' ? 5 : 2;
              const durHours = currentTr
                ? Math.max(1, Math.round((currentTr.exit_time - currentTr.entry_time) / 3600))
                : 0;

              return (
                <>
                  <div className="rounded-xl border border-slate-800/80 bg-[#0a0f1a] overflow-hidden">
                    {/* Üst Başlık + ◀ Önceki / Sonraki İşlem ▶ Gezinti */}
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-2.5">
                      <div className="flex items-center gap-2.5">
                        <div className="text-xs font-semibold text-white">
                          Grafik İnceleme: {selectedRes.strategy_name}
                        </div>
                        {selectedRes.timeframe && (
                          <span className="font-num rounded bg-cyan-500/15 border border-cyan-500/30 px-2 py-0.5 text-[11px] font-semibold text-cyan-300">
                            {selectedRes.timeframe.toUpperCase()}
                          </span>
                        )}
                        <span className="font-num rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                          {tradesList.length} işlem
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={showAllTrades}
                            onChange={(e) => setShowAllTrades(e.target.checked)}
                            className="accent-blue-500"
                          />
                          Diğer İşlemleri Göster
                        </label>

                        {tradesList.length > 0 && (
                          <div className="inline-flex items-center rounded-lg border border-slate-800 bg-[#070b12]">
                            <button
                              type="button"
                              disabled={selIdx <= 0}
                              onClick={() => selIdx > 0 && handleSelectTrade(tradesList[selIdx - 1])}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] text-slate-300 hover:text-white disabled:opacity-35"
                              title="Önceki İşlem"
                            >
                              <ChevronLeft className="h-3.5 w-3.5" />
                              Önceki
                            </button>
                            <span className="font-num border-x border-slate-800 px-2.5 py-1 text-[11px] text-blue-300">
                              #{currentTr?.id ?? '-'} / {tradesList.length}
                            </span>
                            <button
                              type="button"
                              disabled={selIdx < 0 || selIdx >= tradesList.length - 1}
                              onClick={() =>
                                selIdx >= 0 &&
                                selIdx < tradesList.length - 1 &&
                                handleSelectTrade(tradesList[selIdx + 1])
                              }
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] text-slate-300 hover:text-white disabled:opacity-35"
                              title="Sonraki İşlem"
                            >
                              Sonraki
                              <ChevronRight className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Seçili İşlem Özet Şeridi (Giriş -> Çıkış + Neden) */}
                    {currentTr && (
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/70 bg-[#080d17] px-4 py-2 text-xs">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`rounded px-2 py-0.5 text-[11px] font-bold ${
                              currentTr.direction === 'BUY'
                                ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30'
                                : 'bg-rose-500/15 text-rose-400 border border-rose-500/30'
                            }`}
                          >
                            {currentTr.direction} #{currentTr.id}
                          </span>
                          <span className="font-num text-[11px] text-slate-300">
                            Giriş <b className="text-blue-300">{currentTr.entry_price.toFixed(digits)}</b> → Çıkış{' '}
                            <b className={currentTr.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                              {currentTr.exit_price.toFixed(digits)}
                            </b>
                          </span>
                          <span className="font-num text-[11px] text-slate-500">({durHours} saat)</span>
                          <span className="text-[11px] text-slate-400">· {currentTr.reason}</span>
                        </div>

                        <div className="flex flex-wrap items-center gap-3 font-num text-[11px]">
                          <span className="text-rose-400">SL: {currentTr.stop_loss.toFixed(digits)}</span>
                          <span className="text-emerald-400">TP: {currentTr.take_profit.toFixed(digits)}</span>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-300">
                            {currentTr.exit_reason}
                          </span>
                          <span
                            className={`font-bold ${
                              currentTr.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {currentTr.pnl >= 0 ? '+' : ''}${currentTr.pnl.toFixed(2)} ({currentTr.r_multiple}R)
                          </span>
                        </div>
                      </div>
                    )}

                    <div className="h-[430px]">
                      <ChartCanvas
                        chartKey={`${chartWindowKey}-${selectedRes.strategy_id}`}
                        bars={chartBars}
                        overlays={chartOverlays}
                        layers={{ fvg: true, ob: true, bos: true, swings: false, liquidity: false }}
                        backtestTrades={tradesList}
                        selectedTrade={currentTr}
                        showAllTrades={showAllTrades}
                        focusTrade={currentTr}
                        digits={digits}
                        timezone={timezone}
                        sourceLabel={result.data_health?.price_basis || result.source}
                        height={430}
                      />
                    </div>
                  </div>

                  <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 overflow-x-auto">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-2.5">
                      İşlem Geçmişi — {selectedRes.strategy_name} (Son 150 / Toplam {tradesList.length})
                    </h3>
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-slate-800 text-[11px] text-slate-500">
                          <th className="py-2 pr-2">#</th>
                          <th className="py-2 pr-3">Tarih ({getTimezoneShortLabel(timezone)})</th>
                          <th className="py-2 pr-3">Yön</th>
                          <th className="py-2 pr-3 text-right">Giriş</th>
                          <th className="py-2 pr-3 text-right">Çıkış</th>
                          <th className="py-2 pr-3 text-right">Lot</th>
                          <th className="py-2 pr-3">Neden</th>
                          <th className="py-2 pr-3 text-right">R</th>
                          <th className="py-2 text-right">Net PnL</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/50 font-num">
                        {tradesList
                          .slice(-150)
                          .reverse()
                          .map((t) => {
                            const isSel = currentTr?.id === t.id;
                            return (
                              <tr
                                key={t.id}
                                onClick={() => handleSelectTrade(t)}
                                className={`cursor-pointer transition ${
                                  isSel
                                    ? 'bg-blue-500/15 ring-1 ring-inset ring-blue-500/40'
                                    : 'hover:bg-slate-800/35'
                                }`}
                              >
                                <td className="py-2 pr-2 text-slate-400">#{t.id}</td>
                                <td className="py-2 pr-3 text-slate-400">
                                  {formatDateTimeInTz(t.entry_time, timezone)}
                                </td>
                                <td className="py-2 pr-3">
                                  <span className={t.direction === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}>
                                    {t.direction}
                                  </span>
                                </td>
                                <td className="py-2 pr-3 text-right text-slate-200">{t.entry_price}</td>
                                <td className="py-2 pr-3 text-right text-slate-300">{t.exit_price}</td>
                                <td className="py-2 pr-3 text-right text-slate-400">{t.lot_size}</td>
                                <td className="py-2 pr-3 font-sans text-slate-400">{t.exit_reason}</td>
                                <td className="py-2 pr-3 text-right text-slate-300">{t.r_multiple}R</td>
                                <td
                                  className={`py-2 text-right font-semibold ${
                                    t.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                                  }`}
                                >
                                  {t.pnl >= 0 ? '+' : ''}${t.pnl.toFixed(2)}
                                </td>
                              </tr>
                            );
                          })}
                        {tradesList.length === 0 && (
                          <tr>
                            <td colSpan={9} className="py-6 text-center font-sans text-slate-500">
                              Bu pencerede giriş şartlarını karşılayan işlem oluşmadı.
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                </>
              );
            })()}
          </>
        )}
      </div>
    </div>
  );
};
