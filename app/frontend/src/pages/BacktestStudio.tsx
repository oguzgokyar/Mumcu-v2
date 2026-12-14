import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BarChart3,
  Check,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Copy,
  Database,
  Download,
  FileText,
  Link2,
  Play,
  Plus,
  RotateCcw,
  Save,
  Search,
  Sparkles,
  Tag,
  Upload,
  X,
} from 'lucide-react';
import { DynamicParamsForm } from '../components/DynamicParamsForm';
import { EquityChart } from '../components/EquityChart';
import { StrategyChartPanel } from '../components/StrategyChartPanel';
import { api } from '../services/api';
import type {
  BacktestRunResult,
  BacktestStrategyResult,
  BacktestTagDef,
  BacktestTrade,
  BarData,
  GlobalSettings,
  HistoricalArchiveStatus,
  InstrumentItem,
  SmcOverlays,
  StrategyMeta,
  StrategyRiskConfig,
  TradeDossierResponse,
} from '../types';
import {
  buildBacktestRunUrl,
  buildBacktestTradeUrl,
  copyShareUrl,
} from '../utils/router';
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

const SINYALCI_FIVE = ['XAUUSD', 'EURUSD', 'GBPUSD', 'USDJPY', 'NAS100'];
const TIMEFRAME_CHOICES = ['5m', '15m', '30m', '1h', '4h', '1d'];
const DEFAULT_RISK_CFG: StrategyRiskConfig = {
  sl_mode: 'strategy',
  sl_value: null,
  tp_mode: 'rr',
  tp_value: null,
};
const TAG_COLOR_STYLES: Record<string, string> = {
  blue: 'border-blue-500/40 bg-blue-500/15 text-blue-300',
  emerald: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  rose: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
  amber: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
  purple: 'border-purple-500/40 bg-purple-500/15 text-purple-300',
  cyan: 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300',
};
const QUICK_TAG_PRESETS: Array<{ name: string; color: string }> = [
  { name: 'Harika Kurulum', color: 'emerald' },
  { name: 'Hatalı Giriş', color: 'rose' },
  { name: 'Erken Stop', color: 'amber' },
  { name: 'Haber / Spike', color: 'purple' },
  { name: 'İncele', color: 'cyan' },
];

function inferDigits(sym: string): number {
  const s = (sym || '').toUpperCase();
  if (s.includes('JPY')) return 3;
  if (
    s.includes('XAU') ||
    s.includes('XAG') ||
    s.includes('NAS') ||
    s.includes('USTEC') ||
    s.includes('US30') ||
    s.includes('SPX') ||
    s.includes('DE40') ||
    s.includes('UK100') ||
    s.includes('WTI') ||
    s.includes('BRENT')
  ) {
    return 2;
  }
  if (s.length === 6 && /^[A-Z]+$/.test(s)) return 5;
  return 2;
}

interface Props {
  watchlist: InstrumentItem[];
  strategies: StrategyMeta[];
  globalSettings?: GlobalSettings | null;
  timezone: ChartTimezoneId;
  deepRunId?: string;
  deepStrategyId?: string;
  deepTradeId?: number;
  deepTradeUid?: string;
  deepSymbol?: string;
  deepTag?: string;
  deepOpenDossier?: boolean;
  onRouteSync?: (url: string, replace?: boolean) => void;
  onStrategiesUpdated?: () => Promise<void> | void;
}

export const BacktestStudio: React.FC<Props> = ({
  watchlist,
  strategies,
  globalSettings,
  timezone,
  deepRunId,
  deepStrategyId,
  deepTradeId,
  deepTradeUid,
  deepSymbol,
  deepTag,
  deepOpenDossier,
  onRouteSync,
  onStrategiesUpdated,
}) => {
  const [selectedSymbols, setSelectedSymbols] = useState<string[]>(['XAUUSD']);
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
  const [defaultTfMap, setDefaultTfMap] = useState<Record<string, string>>({});
  const [riskMap, setRiskMap] = useState<Record<string, StrategyRiskConfig>>({});
  const [activeParamTab, setActiveParamTab] = useState<string>(strategies[0]?.id || '');
  const [savingDefaults, setSavingDefaults] = useState(false);
  const [defaultsMessage, setDefaultsMessage] = useState<string | null>(null);

  const [archiveStatuses, setArchiveStatuses] = useState<Record<string, HistoricalArchiveStatus>>({});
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
  const [activeSymbolFilter, setActiveSymbolFilter] = useState<string>('ALL');
  const [chartBars, setChartBars] = useState<BarData[]>([]);
  const [chartOverlays, setChartOverlays] = useState<SmcOverlays | null>(null);
  const [chartSymbol, setChartSymbol] = useState<string>('XAUUSD');
  const [chartTimeframe, setChartTimeframe] = useState<string>('1h');
  const [chartStrategyId, setChartStrategyId] = useState<string>('');
  const [chartWindowKey, setChartWindowKey] = useState<string>('');
  const [selectedTrade, setSelectedTrade] = useState<BacktestTrade | null>(null);
  const [showAllTrades, setShowAllTrades] = useState(false);

  // Etiket sekmeleri, işlem notu & AI analiz paketi (dossier) durumları
  const [activeTagTab, setActiveTagTab] = useState<string>('ALL');
  const [newTagOpen, setNewTagOpen] = useState(false);
  const [newTagName, setNewTagName] = useState('');
  const [newTagColor, setNewTagColor] = useState('blue');
  const [noteDraft, setNoteDraft] = useState('');
  const [savingAnn, setSavingAnn] = useState(false);
  const [uidSearch, setUidSearch] = useState('');
  const [searchingUid, setSearchingUid] = useState(false);
  const [dossierModal, setDossierModal] = useState<TradeDossierResponse | null>(null);
  const [loadingDossierUid, setLoadingDossierUid] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const [history, setHistory] = useState<
    Array<{ id: string; created_at: string; symbol: string; timeframe: string; source: string; strategies: string[] }>
  >([]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((curr) => (curr === msg ? null : curr));
    }, 2600);
  }, []);

  const primarySelectedSymbol = selectedSymbols[0] || 'XAUUSD';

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
    const nextTfs: Record<string, string> = {};
    const nextRisks: Record<string, StrategyRiskConfig> = {};
    for (const s of strategies) {
      nextParams[s.id] = { ...s.defaults, ...s.current_params };
      nextTfs[s.id] = (s.default_timeframe || s.recommended_timeframe || '1h').toLowerCase();
      nextRisks[s.id] = s.risk_config ? { ...DEFAULT_RISK_CFG, ...s.risk_config } : { ...DEFAULT_RISK_CFG };
    }
    setParamMap(nextParams);
    setDefaultTfMap(nextTfs);
    setRiskMap(nextRisks);
  }, [strategies]);

  useEffect(() => {
    setNoteDraft(selectedTrade?.note || '');
  }, [selectedTrade?.trade_uid, selectedTrade?.id, selectedTrade?.note]);

  const symbolOptions = useMemo(
    () =>
      Array.from(
        new Set([...SINYALCI_FIVE, ...watchlist.map((w) => w.symbol)])
      ),
    [watchlist]
  );

  const refreshArchiveStatuses = useCallback(async (syms: string[]) => {
    try {
      const results = await Promise.all(
        syms.map((s) =>
          api
            .getHistoricalStatus(s)
            .then((r) => r.items[0] || null)
            .catch(() => null)
        )
      );
      const next: Record<string, HistoricalArchiveStatus> = {};
      for (const item of results) {
        if (item) next[item.symbol] = item;
      }
      setArchiveStatuses((prev) => ({ ...prev, ...next }));
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    refreshArchiveStatuses(symbolOptions);
  }, [symbolOptions, refreshArchiveStatuses]);

  const toggleSymbol = (sym: string) => {
    setSelectedSymbols((prev) => {
      if (source === 'csv') return [sym];
      const exists = prev.includes(sym);
      const next = exists ? prev.filter((x) => x !== sym) : [...prev, sym];
      return next.length > 0 ? next : [sym];
    });
  };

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
      for (const sym of selectedSymbols) {
        const res = await api.syncHistorical(sym, 4, force);
        setArchiveStatuses((prev) => ({ ...prev, [sym]: res.status }));
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSyncingArchive(false);
    }
  };

  const handleSaveStrategyDefaults = async (
    stratId: string,
    overrideParams?: Record<string, unknown>,
    overrideTf?: string,
    overrideRisk?: StrategyRiskConfig
  ) => {
    setSavingDefaults(true);
    setDefaultsMessage(null);
    setError(null);
    try {
      const meta = strategies.find((s) => s.id === stratId);
      const nextParams = overrideParams ?? paramMap[stratId] ?? meta?.defaults ?? {};
      const nextTf = overrideTf ?? defaultTfMap[stratId] ?? meta?.default_timeframe ?? meta?.recommended_timeframe ?? '1h';
      const nextRisk = overrideRisk ?? riskMap[stratId] ?? meta?.risk_config ?? { ...DEFAULT_RISK_CFG };
      await api.updateStrategySettings(stratId, {
        default_timeframe: nextTf,
        params: nextParams,
        risk_config: nextRisk,
      });
      await onStrategiesUpdated?.();
      setDefaultsMessage(`${meta?.name || stratId} varsayılanları kaydedildi (${nextTf.toUpperCase()})`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingDefaults(false);
    }
  };

  const handleResetStrategyDefaults = async (stratId: string) => {
    setSavingDefaults(true);
    setDefaultsMessage(null);
    setError(null);
    try {
      const res = await api.resetStrategyDefaults(stratId);
      const updated = res.strategy;
      setParamMap((prev) => ({ ...prev, [stratId]: { ...updated.defaults, ...updated.current_params } }));
      setDefaultTfMap((prev) => ({
        ...prev,
        [stratId]: (updated.default_timeframe || updated.recommended_timeframe || '1h').toLowerCase(),
      }));
      setRiskMap((prev) => ({
        ...prev,
        [stratId]: updated.risk_config ? { ...DEFAULT_RISK_CFG, ...updated.risk_config } : { ...DEFAULT_RISK_CFG },
      }));
      await onStrategiesUpdated?.();
      setDefaultsMessage(`${updated.name} fabrika varsayılanlarına sıfırlandı`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingDefaults(false);
    }
  };

  const handleRevertLocalDefaults = (stratMeta: StrategyMeta) => {
    setParamMap((prev) => ({
      ...prev,
      [stratMeta.id]: { ...stratMeta.defaults, ...stratMeta.current_params },
    }));
    setDefaultTfMap((prev) => ({
      ...prev,
      [stratMeta.id]: (stratMeta.default_timeframe || stratMeta.recommended_timeframe || '1h').toLowerCase(),
    }));
    setRiskMap((prev) => ({
      ...prev,
      [stratMeta.id]: stratMeta.risk_config
        ? { ...DEFAULT_RISK_CFG, ...stratMeta.risk_config }
        : { ...DEFAULT_RISK_CFG },
    }));
    setDefaultsMessage('Kayıtlı varsayılanlara geri dönüldü');
  };

  const loadTradeChartWindow = useCallback(
    async (
      runRes: BacktestRunResult,
      trade: BacktestTrade,
      fallbackStrat?: BacktestStrategyResult | null
    ) => {
      const stratObj =
        fallbackStrat ||
        runRes.results.find((r) => r.strategy_id === trade.strategy_id) ||
        runRes.results[0];
      const targetStratId = trade.strategy_id || stratObj?.strategy_id || '';
      // Kesin zaman dilimi paritesi: işlemin kendi karar zaman dilimini kullan!
      const targetTf = (
        trade.timeframe ||
        stratObj?.timeframe ||
        runRes.primary_timeframe ||
        runRes.timeframe
      ).toLowerCase();
      const tradeSym = trade.symbol || runRes.primary_symbol || runRes.symbol;
      const isCsvOrLocal = runRes.source === 'csv';

      if (isCsvOrLocal) {
        const tfChart = runRes.timeframe_charts?.[targetTf];
        setChartBars(tfChart?.bars || runRes.bars);
        setChartOverlays(stratObj?.overlays || tfChart?.overlays || runRes.overlays);
        setChartSymbol(tradeSym);
        setChartTimeframe(targetTf);
        setChartStrategyId(targetStratId);
        setChartWindowKey(`${runRes.run_id}-${tradeSym}-${targetStratId}-${targetTf}-t${trade.id}`);
        return;
      }

      try {
        const mid = Math.floor((trade.entry_time + trade.exit_time) / 2);
        const win = await api.getBacktestBarsWindow(tradeSym, targetTf, mid, {
          candleAlign: runRes.data_health?.candle_align,
          strategyId: targetStratId,
          runId: runRes.run_id,
          entryTime: trade.entry_time,
        });
        if (win.bars.length > 0) {
          setChartBars(win.bars);
          setChartOverlays(win.overlays);
          setChartSymbol(tradeSym);
          setChartTimeframe(targetTf);
          setChartStrategyId(targetStratId);
          setChartWindowKey(`${runRes.run_id}-${tradeSym}-${targetStratId}-${targetTf}-t${trade.id}`);
        }
      } catch {
        // Arşiv penceresi yüklenemezse stratejinin son penceresine düş
        const tfChart = runRes.timeframe_charts?.[targetTf];
        setChartBars(tfChart?.bars || runRes.bars);
        setChartOverlays(stratObj?.overlays || tfChart?.overlays || runRes.overlays);
        setChartSymbol(tradeSym);
        setChartTimeframe(targetTf);
        setChartStrategyId(targetStratId);
        setChartWindowKey(`${runRes.run_id}-${tradeSym}-${targetStratId}-${targetTf}-fallback`);
      }
    },
    []
  );

  const applyStrategyChart = useCallback(
    (runRes: BacktestRunResult, stratRes?: BacktestStrategyResult | null, symbolFilter = 'ALL') => {
      const targetStrat = stratRes || runRes.results[0] || null;
      const sid = targetStrat?.strategy_id || '';
      setActiveResultStrat(sid);
      setActiveTagTab('ALL');
      const tfKey = (targetStrat?.timeframe || runRes.primary_timeframe || runRes.timeframe).toLowerCase();
      const tfChart = runRes.timeframe_charts?.[tfKey];
      const leadSym =
        symbolFilter !== 'ALL'
          ? symbolFilter
          : runRes.primary_symbol || runRes.symbols?.[0] || runRes.symbol;
      setChartBars(tfChart?.bars || runRes.bars);
      setChartOverlays(targetStrat?.overlays || tfChart?.overlays || runRes.overlays);
      setChartSymbol(leadSym);
      setChartTimeframe(tfKey);
      setChartStrategyId(sid);
      setChartWindowKey(`${runRes.run_id}-${leadSym}-${sid}-${tfKey}-tail`);

      if (targetStrat) {
        const filteredTrades =
          symbolFilter === 'ALL'
            ? targetStrat.trades
            : targetStrat.trades.filter((t) => t.symbol === symbolFilter);
        const lastTr = filteredTrades.length > 0 ? filteredTrades[filteredTrades.length - 1] : null;
        setSelectedTrade(lastTr);
        if (lastTr) {
          void loadTradeChartWindow(runRes, lastTr, targetStrat);
          onRouteSync?.(
            buildBacktestTradeUrl(runRes.run_id, sid, lastTr.id, { symbol: symbolFilter }),
            true
          );
        } else {
          onRouteSync?.(buildBacktestRunUrl(runRes.run_id, { strategyId: sid, symbol: symbolFilter }), true);
        }
      } else {
        setSelectedTrade(null);
        onRouteSync?.(buildBacktestRunUrl(runRes.run_id), true);
      }
    },
    [loadTradeChartWindow, onRouteSync]
  );

  // Paylaşılan özel linkten (/backtest/runs/:runId/:strategyId/trades/:tradeId veya /backtest/trade/:uid) otomatik yükleme
  const lastDeepKeyRef = React.useRef<string>('');
  useEffect(() => {
    const deepKey = `${deepRunId || ''}|${deepStrategyId || ''}|${deepTradeId ?? ''}|${deepTradeUid || ''}|${deepSymbol || ''}|${deepTag || ''}|${deepOpenDossier ? '1' : '0'}`;
    if (!deepRunId && !deepTradeUid) return;
    if (lastDeepKeyRef.current === deepKey) return;
    // Zaten hafızada aynı run + aynı seçili trade yüklüyse tekrar çekme
    if (
      result &&
      deepRunId &&
      result.run_id === deepRunId &&
      (!deepStrategyId || activeResultStrat === deepStrategyId) &&
      (!deepTradeId || selectedTrade?.id === deepTradeId) &&
      !deepOpenDossier
    ) {
      lastDeepKeyRef.current = deepKey;
      return;
    }
    lastDeepKeyRef.current = deepKey;

    let cancelled = false;
    (async () => {
      setError(null);
      try {
        let targetRunId = deepRunId;
        let targetStratId = deepStrategyId;
        let targetTradeId = deepTradeId;
        let preloadedDossier: TradeDossierResponse | null = null;

        if (!targetRunId && deepTradeUid) {
          preloadedDossier = await api.getTradeDossier(deepTradeUid);
          targetRunId = preloadedDossier.run_id;
          targetStratId = preloadedDossier.strategy_id;
          targetTradeId = preloadedDossier.trade_id;
        }
        if (!targetRunId || cancelled) return;

        const loadedRun =
          result && result.run_id === targetRunId ? result : await api.getBacktestRun(targetRunId);
        if (cancelled) return;

        setResult(loadedRun);
        const symF = deepSymbol || 'ALL';
        const tagF = deepTag || 'ALL';
        setActiveSymbolFilter(symF);
        setActiveTagTab(tagF);

        const stratObj =
          (targetStratId
            ? loadedRun.results.find((r) => r.strategy_id === targetStratId)
            : null) || loadedRun.results[0];
        if (!stratObj) return;
        setActiveResultStrat(stratObj.strategy_id);

        const foundTrade =
          (targetTradeId != null
            ? stratObj.trades.find((t) => t.id === targetTradeId)
            : null) ||
          (deepTradeUid
            ? stratObj.trades.find((t) => t.trade_uid === deepTradeUid)
            : null) ||
          stratObj.trades[stratObj.trades.length - 1] ||
          null;

        if (foundTrade) {
          setSelectedTrade(foundTrade);
          await loadTradeChartWindow(loadedRun, foundTrade, stratObj);
          if (deepOpenDossier && foundTrade.trade_uid) {
            const dos = preloadedDossier || (await api.getTradeDossier(foundTrade.trade_uid));
            if (!cancelled) setDossierModal(dos);
          }
        } else {
          applyStrategyChart(loadedRun, stratObj, symF);
        }
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [
    deepRunId,
    deepStrategyId,
    deepTradeId,
    deepTradeUid,
    deepSymbol,
    deepTag,
    deepOpenDossier,
    result,
    activeResultStrat,
    selectedTrade?.id,
    applyStrategyChart,
    loadTradeChartWindow,
  ]);

  const handleRun = async () => {
    setRunning(true);
    setError(null);
    setSelectedTrade(null);
    setActiveSymbolFilter('ALL');
    setActiveTagTab('ALL');
    try {
      const runSyms = source === 'csv' ? [primarySelectedSymbol] : selectedSymbols;
      const res = await api.runBacktest({
        symbol: runSyms[0],
        symbols: runSyms,
        timeframe: timeframeMode === 'strategy_default' ? 'auto' : timeframe,
        timeframe_mode: timeframeMode,
        strategy_ids: selectedStrategies,
        strategy_params: paramMap,
        strategy_risk: riskMap,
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
      applyStrategyChart(res, res.results[0], 'ALL');
      refreshArchiveStatuses(runSyms);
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
      result.results.find((r) => r.strategy_id === (trade.strategy_id || activeResultStrat)) ||
      result.results[0];
    if (stratObj) {
      onRouteSync?.(
        buildBacktestTradeUrl(result.run_id, stratObj.strategy_id, trade.id, {
          symbol: activeSymbolFilter,
          tag: activeTagTab,
        })
      );
    }
    await loadTradeChartWindow(result, trade, stratObj);
  };

  const handleShareTradeLink = async (trade: BacktestTrade) => {
    if (!result) return;
    const sid = trade.strategy_id || activeResultStrat || result.results[0]?.strategy_id || '';
    const url = buildBacktestTradeUrl(result.run_id, sid, trade.id, {
      symbol: activeSymbolFilter,
      tag: activeTagTab,
    });
    const full = await copyShareUrl(url);
    onRouteSync?.(url, true);
    showToast(`İşlem paylaşım linki kopyalandı: ${full}`);
  };

  const syncTradeAnnotationInState = (
    tradeUid: string,
    tags: string[],
    note: string,
    runTags?: BacktestTagDef[]
  ) => {
    setResult((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        run_tags: runTags ?? prev.run_tags,
        results: prev.results.map((r) => ({
          ...r,
          trades: r.trades.map((t) =>
            t.trade_uid === tradeUid ? { ...t, tags, note } : t
          ),
        })),
      };
    });
    setSelectedTrade((prev) =>
      prev && prev.trade_uid === tradeUid ? { ...prev, tags, note } : prev
    );
  };

  const handleToggleTradeTag = async (trade: BacktestTrade, tagName: string) => {
    if (!result || !trade.trade_uid) return;
    const cur = trade.tags || [];
    const next = cur.includes(tagName)
      ? cur.filter((x) => x !== tagName)
      : [...cur, tagName];
    setSavingAnn(true);
    try {
      const res = await api.updateTradeAnnotation(trade.trade_uid, {
        run_id: result.run_id,
        strategy_id: trade.strategy_id,
        trade_id: trade.id,
        tags: next,
        note: trade.note || '',
      });
      syncTradeAnnotationInState(trade.trade_uid, res.tags, res.note, res.run_tags);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingAnn(false);
    }
  };

  const handleSaveTradeNote = async (trade: BacktestTrade) => {
    if (!result || !trade.trade_uid) return;
    setSavingAnn(true);
    try {
      const res = await api.updateTradeAnnotation(trade.trade_uid, {
        run_id: result.run_id,
        strategy_id: trade.strategy_id,
        trade_id: trade.id,
        tags: trade.tags || [],
        note: noteDraft,
      });
      syncTradeAnnotationInState(trade.trade_uid, res.tags, res.note, res.run_tags);
      showToast('İşlem notu kaydedildi');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSavingAnn(false);
    }
  };

  const handleCreateRunTag = async (name: string, color: string) => {
    if (!result || !name.trim()) return;
    try {
      const res = await api.createBacktestTag(result.run_id, name.trim(), color);
      setResult((prev) => (prev ? { ...prev, run_tags: res.tags } : prev));
      setNewTagName('');
      setNewTagOpen(false);
      showToast(`"${name.trim()}" etiketi eklendi`);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleDeleteRunTag = async (tagName: string) => {
    if (!result) return;
    try {
      const res = await api.deleteBacktestTag(result.run_id, tagName);
      setResult((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          run_tags: res.tags,
          results: prev.results.map((r) => ({
            ...r,
            trades: r.trades.map((t) => ({
              ...t,
              tags: (t.tags || []).filter((x) => x !== tagName),
            })),
          })),
        };
      });
      setSelectedTrade((prev) =>
        prev ? { ...prev, tags: (prev.tags || []).filter((x) => x !== tagName) } : prev
      );
      if (activeTagTab === tagName) setActiveTagTab('ALL');
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleCopyUid = async (uid: string) => {
    try {
      await navigator.clipboard.writeText(uid);
      showToast(`Unik kimlik kopyalandı: ${uid}`);
    } catch {
      showToast(uid);
    }
  };

  const handleCopyAiPrompt = async (tradeUid: string, openPreview = false) => {
    setLoadingDossierUid(tradeUid);
    setError(null);
    try {
      const data = await api.getTradeDossier(tradeUid);
      if (openPreview) {
        setDossierModal(data);
      } else {
        await navigator.clipboard.writeText(data.ai_prompt);
        showToast(`AI analiz paketi kopyalandı (${data.dossier.ohlcv_window.length} mum + anatomi)`);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingDossierUid(null);
    }
  };

  const handleFindByUid = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = uidSearch.trim();
    if (!cleaned) return;
    setSearchingUid(true);
    setError(null);
    try {
      const data = await api.getTradeDossier(cleaned);
      const loadedRun = await api.getBacktestRun(data.run_id);
      setResult(loadedRun);
      setActiveSymbolFilter('ALL');
      setActiveTagTab('ALL');
      const stratRes = loadedRun.results.find((r) => r.strategy_id === data.strategy_id) || loadedRun.results[0];
      setActiveResultStrat(stratRes?.strategy_id || '');
      const foundTr = stratRes?.trades.find((t) => t.trade_uid === cleaned || t.id === data.trade_id) || null;
      if (foundTr) {
        setSelectedTrade(foundTr);
        await loadTradeChartWindow(loadedRun, foundTr, stratRes);
        showToast(`İşlem bulundu: ${cleaned}`);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSearchingUid(false);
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

  const isActiveStratDirty = useMemo(() => {
    if (!activeStratMeta) return false;
    const savedParams = { ...activeStratMeta.defaults, ...activeStratMeta.current_params };
    const localParams = paramMap[activeStratMeta.id] || savedParams;
    const savedTf = (activeStratMeta.default_timeframe || activeStratMeta.recommended_timeframe || '1h').toLowerCase();
    const localTf = (defaultTfMap[activeStratMeta.id] || savedTf).toLowerCase();
    const savedRisk = activeStratMeta.risk_config
      ? { ...DEFAULT_RISK_CFG, ...activeStratMeta.risk_config }
      : { ...DEFAULT_RISK_CFG };
    const localRisk = riskMap[activeStratMeta.id] || savedRisk;
    return (
      localTf !== savedTf ||
      JSON.stringify(localParams) !== JSON.stringify(savedParams) ||
      JSON.stringify(localRisk) !== JSON.stringify(savedRisk)
    );
  }, [activeStratMeta, paramMap, defaultTfMap, riskMap]);

  const readySelectedCount = selectedSymbols.filter((s) => archiveStatuses[s]?.ready).length;
  const primaryArchiveStatus = archiveStatuses[primarySelectedSymbol] || null;

  const isMultiResult = Boolean(result?.is_multi_symbol && (result.symbols?.length ?? 0) > 1);

  const displayedComparison = useMemo(() => {
    if (!result) return [];
    if (!isMultiResult || activeSymbolFilter === 'ALL') return result.comparison;
    return result.results.map((r) => {
      const sb = r.symbol_breakdown?.find((x) => x.symbol === activeSymbolFilter);
      if (!sb) {
        const base = result.comparison.find((c) => c.strategy_id === r.strategy_id);
        return (
          base || {
            strategy_id: r.strategy_id,
            strategy_name: r.strategy_name,
            timeframe: r.timeframe,
            bars_count: 0,
            warning: null,
            ...r.metrics,
          }
        );
      }
      return {
        strategy_id: r.strategy_id,
        strategy_name: r.strategy_name,
        timeframe: r.timeframe,
        bars_count: sb.bars_count,
        warning: sb.warning,
        ...sb.metrics,
      };
    });
  }, [result, isMultiResult, activeSymbolFilter]);

  const displayedEquityResults = useMemo(() => {
    if (!result) return [];
    if (!isMultiResult || activeSymbolFilter === 'ALL') return result.results;
    return result.results.map((r) => {
      const sb = r.symbol_breakdown?.find((x) => x.symbol === activeSymbolFilter);
      return sb ? { ...r, equity_curve: sb.equity_curve, metrics: sb.metrics } : r;
    });
  }, [result, isMultiResult, activeSymbolFilter]);

  const displayedYearly = useMemo(() => {
    if (!selectedRes) return [];
    if (!isMultiResult || activeSymbolFilter === 'ALL') return selectedRes.yearly_breakdown || [];
    const sb = selectedRes.symbol_breakdown?.find((x) => x.symbol === activeSymbolFilter);
    return sb?.yearly_breakdown || [];
  }, [selectedRes, isMultiResult, activeSymbolFilter]);

  const displayedTrades = useMemo(() => {
    if (!selectedRes) return [];
    if (!isMultiResult || activeSymbolFilter === 'ALL') return selectedRes.trades;
    return selectedRes.trades.filter((t) => t.symbol === activeSymbolFilter);
  }, [selectedRes, isMultiResult, activeSymbolFilter]);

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
              <div className="flex items-center justify-between mb-1">
                <label className="text-[11px] text-slate-400">
                  Pariteler ({selectedSymbols.length} seçili)
                </label>
                {source !== 'csv' && (
                  <div className="flex items-center gap-1 text-[10px]">
                    <button
                      type="button"
                      onClick={() => setSelectedSymbols([...SINYALCI_FIVE])}
                      className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-cyan-300 hover:border-cyan-500"
                      title="XAUUSD, EURUSD, GBPUSD, USDJPY, NAS100"
                    >
                      5&apos;li
                    </button>
                    <button
                      type="button"
                      onClick={() => setSelectedSymbols([...symbolOptions])}
                      className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-300 hover:border-blue-500"
                    >
                      Tümü
                    </button>
                    <button
                      type="button"
                      onClick={() => setSelectedSymbols([primarySelectedSymbol])}
                      className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-400 hover:text-white"
                    >
                      Tekil
                    </button>
                  </div>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5 rounded-lg border border-slate-800 bg-[#070b12] p-2 max-h-32 overflow-y-auto">
                {symbolOptions.map((s) => {
                  const active = selectedSymbols.includes(s);
                  const ready = Boolean(archiveStatuses[s]?.ready);
                  return (
                    <button
                      key={s}
                      type="button"
                      onClick={() => toggleSymbol(s)}
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] font-medium transition ${
                        active
                          ? 'border-blue-500/70 bg-blue-600/25 text-white'
                          : 'border-slate-800 bg-[#0d1320] text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${
                          ready ? 'bg-emerald-400' : 'bg-amber-400'
                        }`}
                        title={ready ? '4Y arşiv hazır' : 'Arşiv eksik'}
                      />
                      {s}
                    </button>
                  );
                })}
              </div>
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
                if (next === 'csv') {
                  setSelectedSymbols(
                    csvName.toUpperCase().includes('EURUSD') ? ['EURUSD'] : [primarySelectedSymbol]
                  );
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
                    {selectedSymbols.length === 1
                      ? `${primarySelectedSymbol} Arşivi`
                      : `Seçili Arşivler (${selectedSymbols.length})`}
                  </span>
                  {selectedSymbols.length === 1 ? (
                    primaryArchiveStatus?.ready ? (
                      <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-400">
                        <CheckCircle2 className="h-3 w-3" />
                        {primaryArchiveStatus.coverage_years} Yıl Hazır
                      </span>
                    ) : (
                      <span className="text-[10px] text-amber-400">İndirilmedi</span>
                    )
                  ) : (
                    <span
                      className={`text-[10px] font-semibold ${
                        readySelectedCount === selectedSymbols.length
                          ? 'text-emerald-400'
                          : 'text-amber-400'
                      }`}
                    >
                      {readySelectedCount}/{selectedSymbols.length} Hazır
                    </span>
                  )}
                </div>

                {selectedSymbols.length === 1 && primaryArchiveStatus?.ready && (
                  <div className="font-num text-[10px] text-slate-400">
                    {primaryArchiveStatus.start_date?.slice(0, 10)} →{' '}
                    {primaryArchiveStatus.end_date?.slice(0, 10)} ·{' '}
                    {(primaryArchiveStatus.bars_m1 / 1000).toFixed(0)}K kayıt ({primaryArchiveStatus.size_mb} MB)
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
                    ? 'Seçili Arşivler İndiriliyor...'
                    : readySelectedCount === selectedSymbols.length
                      ? 'Seçili Eksik Ayları Güncelle'
                      : `Eksik Arşivleri İndir (${selectedSymbols.length - readySelectedCount} parite)`}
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

          {/* Dinamik Strateji Parametreleri & Varsayılan Yönetimi */}
          {activeStratMeta && (
            <div className="border-t border-slate-800 pt-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium text-slate-300">
                  Strateji Parametre & Varsayılanları
                </span>
                {isActiveStratDirty && (
                  <span className="rounded bg-amber-500/15 border border-amber-500/40 px-1.5 py-0.5 text-[10px] text-amber-300">
                    Kaydedilmedi
                  </span>
                )}
              </div>

              <div className="flex flex-wrap gap-1">
                {strategies
                  .filter((s) => selectedStrategies.includes(s.id))
                  .map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      onClick={() => {
                        setActiveParamTab(s.id);
                        setDefaultsMessage(null);
                      }}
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

              {/* Strateji Varsayılan Zaman Dilimi */}
              <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#090e18] px-2.5 py-1.5">
                <span className="text-[11px] text-slate-400">Varsayılan TF</span>
                <select
                  value={
                    defaultTfMap[activeStratMeta.id] ||
                    activeStratMeta.default_timeframe ||
                    activeStratMeta.recommended_timeframe ||
                    '1h'
                  }
                  onChange={(e) => {
                    setDefaultTfMap((prev) => ({
                      ...prev,
                      [activeStratMeta.id]: e.target.value,
                    }));
                    setDefaultsMessage(null);
                  }}
                  className="rounded border border-slate-700 bg-[#070b12] px-2 py-0.5 text-[11px] font-num text-cyan-300"
                >
                  {TIMEFRAME_CHOICES.map((tf) => (
                    <option key={tf} value={tf}>
                      {tf.toUpperCase()}
                    </option>
                  ))}
                </select>
              </div>

              {/* Stratejiye Özel SL / TP Ayarı */}
              {(() => {
                const curRisk = riskMap[activeStratMeta.id] || { ...DEFAULT_RISK_CFG };
                const setRiskPatch = (patch: Partial<StrategyRiskConfig>) => {
                  setRiskMap((prev) => ({
                    ...prev,
                    [activeStratMeta.id]: { ...(prev[activeStratMeta.id] || DEFAULT_RISK_CFG), ...patch },
                  }));
                  setDefaultsMessage(null);
                };
                return (
                  <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2 space-y-1.5">
                    <div className="text-[10px] font-medium text-slate-400">
                      Stratejiye Özel SL / TP
                    </div>
                    <div className="grid grid-cols-2 gap-1.5">
                      <div>
                        <label className="text-[9px] text-slate-500">SL Modu</label>
                        <select
                          value={curRisk.sl_mode}
                          onChange={(e) => {
                            const m = e.target.value as StrategyRiskConfig['sl_mode'];
                            setRiskPatch({
                              sl_mode: m,
                              sl_value:
                                m === 'strategy'
                                  ? null
                                  : curRisk.sl_value ?? (m === 'atr' ? 1.5 : m === 'pips' ? 20 : 0.5),
                            });
                          }}
                          className="mt-0.5 w-full rounded border border-slate-700 bg-[#070b12] px-1.5 py-1 text-[10px] text-slate-200"
                        >
                          <option value="strategy">Yapısal SL</option>
                          <option value="atr">ATR (×ATR)</option>
                          <option value="pips">Sabit Pip</option>
                          <option value="pct">Yüzde (%)</option>
                        </select>
                      </div>
                      <div>
                        <label className="text-[9px] text-slate-500">
                          {curRisk.sl_mode === 'strategy' ? 'SL Değeri' : `SL (${curRisk.sl_mode.toUpperCase()})`}
                        </label>
                        <input
                          type="number"
                          disabled={curRisk.sl_mode === 'strategy'}
                          step={curRisk.sl_mode === 'pips' ? 1 : 0.1}
                          min={0.05}
                          placeholder={curRisk.sl_mode === 'strategy' ? 'Oto' : ''}
                          value={curRisk.sl_value ?? ''}
                          onChange={(e) => {
                            const v = parseFloat(e.target.value);
                            setRiskPatch({ sl_value: Number.isNaN(v) || v <= 0 ? null : v });
                          }}
                          className="font-num mt-0.5 w-full rounded border border-slate-700 bg-[#070b12] px-1.5 py-1 text-[10px] text-rose-300 disabled:opacity-40"
                        />
                      </div>
                      <div>
                        <label className="text-[9px] text-slate-500">TP Modu</label>
                        <select
                          value={curRisk.tp_mode}
                          onChange={(e) => {
                            const m = e.target.value as StrategyRiskConfig['tp_mode'];
                            setRiskPatch({
                              tp_mode: m,
                              tp_value:
                                m === 'rr'
                                  ? curRisk.tp_value
                                  : curRisk.tp_value ?? (m === 'atr' ? 3.0 : m === 'pips' ? 40 : 1.0),
                            });
                          }}
                          className="mt-0.5 w-full rounded border border-slate-700 bg-[#070b12] px-1.5 py-1 text-[10px] text-slate-200"
                        >
                          <option value="rr">R:R (×R)</option>
                          <option value="atr">ATR (×ATR)</option>
                          <option value="pips">Sabit Pip</option>
                          <option value="pct">Yüzde (%)</option>
                        </select>
                      </div>
                      <div>
                        <label className="text-[9px] text-slate-500">
                          {curRisk.tp_mode === 'rr' ? `TP (Global ${tpR}R)` : `TP (${curRisk.tp_mode.toUpperCase()})`}
                        </label>
                        <input
                          type="number"
                          step={curRisk.tp_mode === 'pips' ? 1 : 0.25}
                          min={0.1}
                          placeholder={curRisk.tp_mode === 'rr' ? `${tpR}` : ''}
                          value={curRisk.tp_value ?? ''}
                          onChange={(e) => {
                            const v = parseFloat(e.target.value);
                            setRiskPatch({ tp_value: Number.isNaN(v) || v <= 0 ? null : v });
                          }}
                          className="font-num mt-0.5 w-full rounded border border-slate-700 bg-[#070b12] px-1.5 py-1 text-[10px] text-emerald-300 placeholder:text-slate-600"
                        />
                      </div>
                    </div>
                  </div>
                );
              })()}

              <DynamicParamsForm
                fields={activeStratMeta.fields}
                values={paramMap[activeStratMeta.id] || activeStratMeta.defaults}
                onChange={(next) => {
                  setParamMap((prev) => ({ ...prev, [activeStratMeta.id]: next }));
                  setDefaultsMessage(null);
                }}
                compact
              />

              <div className="grid grid-cols-3 gap-1.5 pt-1">
                <button
                  type="button"
                  disabled={savingDefaults}
                  onClick={() => handleSaveStrategyDefaults(activeStratMeta.id)}
                  className="col-span-2 inline-flex items-center justify-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-600/20 py-1.5 text-[11px] font-semibold text-emerald-300 hover:bg-emerald-600/30 disabled:opacity-50"
                  title="Bu parametreleri ve varsayılan zaman dilimini tüm sistem (Kokpit, Tarayıcı, Otopilot, Backtest) için kalıcı kaydet"
                >
                  <Save className="h-3 w-3" />
                  {savingDefaults ? 'Kaydediliyor...' : 'Varsayılan Kaydet'}
                </button>
                <button
                  type="button"
                  disabled={savingDefaults}
                  onClick={() =>
                    isActiveStratDirty
                      ? handleRevertLocalDefaults(activeStratMeta)
                      : handleResetStrategyDefaults(activeStratMeta.id)
                  }
                  className="inline-flex items-center justify-center gap-1 rounded-md border border-slate-700 bg-slate-900 py-1.5 text-[11px] text-slate-300 hover:text-white disabled:opacity-50"
                  title={
                    isActiveStratDirty
                      ? 'Kaydedilmemiş değişiklikleri geri al'
                      : 'Stratejiyi fabrika varsayılanlarına sıfırla'
                  }
                >
                  <RotateCcw className="h-3 w-3" />
                  {isActiveStratDirty ? 'Geri Al' : 'Fabrika'}
                </button>
              </div>

              {defaultsMessage && (
                <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-[10px] text-emerald-300">
                  {defaultsMessage}
                </div>
              )}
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
                    setActiveSymbolFilter('ALL');
                    applyStrategyChart(loaded, loaded.results[0], 'ALL');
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

      {/* Sağ: UID Arama + Karşılaştırma Tablosu + Equity Curve + Yıllık Kırılım + Ortak Grafik + Etiketli İşlemler */}
      <div className="lg:col-span-8 xl:col-span-9 flex flex-col gap-4">
        {/* Üst Hızlı UID İşlem Arama & Bildirim Çubuğu */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800/80 bg-[#0d1320] px-3.5 py-2">
          <form onSubmit={handleFindByUid} className="flex flex-1 min-w-[240px] items-center gap-2">
            <Search className="h-3.5 w-3.5 text-slate-500 shrink-0" />
            <input
              value={uidSearch}
              onChange={(e) => setUidSearch(e.target.value)}
              placeholder="Unik İşlem ID ile aç (örn. BT-A1B2C3D4E5:sinyalci_mumcu_sweep_choch:12)"
              className="font-num flex-1 bg-transparent text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
            />
            <button
              type="submit"
              disabled={searchingUid || !uidSearch.trim()}
              className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:border-blue-500 hover:text-white disabled:opacity-40"
            >
              {searchingUid ? 'Aranıyor...' : 'İşlemi Aç'}
            </button>
          </form>
          {toast && (
            <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] text-emerald-300">
              <Check className="h-3 w-3" />
              {toast}
            </span>
          )}
        </div>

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

              {isMultiResult && result.symbols && (
                <div className="mb-3 flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-800 bg-[#090e18] p-2">
                  <span className="text-[11px] text-slate-400 mr-1">Parite Filtresi:</span>
                  <button
                    type="button"
                    onClick={() => {
                      setActiveSymbolFilter('ALL');
                      applyStrategyChart(result, selectedRes, 'ALL');
                    }}
                    className={`rounded-md border px-2.5 py-0.5 text-[11px] font-medium transition ${
                      activeSymbolFilter === 'ALL'
                        ? 'border-blue-500/70 bg-blue-600 text-white'
                        : 'border-slate-800 bg-[#0d1320] text-slate-300 hover:text-white'
                    }`}
                  >
                    Tümü ({result.symbols.length} Parite)
                  </button>
                  {result.symbols.map((sym) => (
                    <button
                      key={sym}
                      type="button"
                      onClick={() => {
                        setActiveSymbolFilter(sym);
                        applyStrategyChart(result, selectedRes, sym);
                      }}
                      className={`rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                        activeSymbolFilter === sym
                          ? 'border-cyan-500/70 bg-cyan-600/30 text-cyan-200'
                          : 'border-slate-800 bg-[#0d1320] text-slate-400 hover:text-white'
                      }`}
                    >
                      {sym}
                    </button>
                  ))}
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
                  {displayedComparison.map((row) => (
                    <tr
                      key={row.strategy_id}
                      onClick={() => {
                        const found = result.results.find((x) => x.strategy_id === row.strategy_id);
                        applyStrategyChart(result, found, activeSymbolFilter);
                      }}
                      className={`cursor-pointer transition ${
                        activeResultStrat === row.strategy_id ? 'bg-blue-500/10' : 'hover:bg-slate-800/30'
                      }`}
                    >
                      <td className="py-2.5 pr-3 font-sans font-medium text-white">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span>{row.strategy_name}</span>
                          {row.timeframe && (
                            <span className="font-num rounded bg-cyan-500/10 border border-cyan-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
                              {row.timeframe.toUpperCase()}
                            </span>
                          )}
                          {row.sl_tp_label && (
                            <span className="font-num rounded bg-slate-800/90 border border-slate-700/70 px-1.5 py-0.5 text-[10px] text-slate-300">
                              {row.sl_tp_label}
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
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <div className="text-xs font-semibold text-slate-200">
                  Tam Dönem Bakiye Eğrisi (Equity Curve)
                  {isMultiResult && activeSymbolFilter !== 'ALL' ? ` · ${activeSymbolFilter}` : ''}
                </div>
                {selectedRes && (
                  <button
                    type="button"
                    disabled={savingDefaults}
                    onClick={() =>
                      handleSaveStrategyDefaults(
                        selectedRes.strategy_id,
                        selectedRes.params,
                        selectedRes.timeframe
                      )
                    }
                    className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                    title="Seçili stratejinin bu backtest koşusundaki parametrelerini sistem varsayılanı olarak kaydet"
                  >
                    <Save className="h-3 w-3" />
                    Bu Koşuyu Varsayılan Yap ({selectedRes.strategy_name.split(' ')[0]})
                  </button>
                )}
              </div>
              <EquityChart results={displayedEquityResults} height={240} timezone={timezone} />
            </div>

            {/* Çoklu Parite Kırılım Tablosu */}
            {isMultiResult && selectedRes?.symbol_breakdown && selectedRes.symbol_breakdown.length > 0 && (
              <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 overflow-x-auto">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-2.5">
                  Parite Bazlı Performans Kırılımı — {selectedRes.strategy_name}
                </h3>
                <table className="w-full text-left text-xs font-num">
                  <thead>
                    <tr className="border-b border-slate-800 text-[11px] font-sans text-slate-400">
                      <th className="py-2 pr-3">Parite</th>
                      <th className="py-2 pr-3 text-right">İşlem</th>
                      <th className="py-2 pr-3 text-right">Win Rate</th>
                      <th className="py-2 pr-3 text-right">Profit Factor</th>
                      <th className="py-2 pr-3 text-right">Ort. R</th>
                      <th className="py-2 pr-3 text-right">Max DD</th>
                      <th className="py-2 pr-3 text-right">Getiri %</th>
                      <th className="py-2 text-right">Net PnL</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/50">
                    {selectedRes.symbol_breakdown.map((sb) => {
                      const isSelSym = activeSymbolFilter === sb.symbol;
                      return (
                        <tr
                          key={sb.symbol}
                          onClick={() => {
                            const next = isSelSym ? 'ALL' : sb.symbol;
                            setActiveSymbolFilter(next);
                            applyStrategyChart(result, selectedRes, next);
                          }}
                          className={`cursor-pointer transition ${
                            isSelSym ? 'bg-cyan-500/10' : 'hover:bg-slate-800/30'
                          }`}
                        >
                          <td className="py-2 pr-3 font-sans font-semibold text-white">
                            {sb.symbol}
                            {sb.warning && (
                              <div className="text-[10px] font-normal text-amber-400">{sb.warning}</div>
                            )}
                          </td>
                          <td className="py-2 pr-3 text-right text-slate-300">{sb.metrics.total_trades}</td>
                          <td className="py-2 pr-3 text-right text-blue-300">
                            {sb.metrics.win_rate_pct.toFixed(1)}%
                          </td>
                          <td className="py-2 pr-3 text-right text-slate-200">
                            {sb.metrics.profit_factor.toFixed(2)}
                          </td>
                          <td className="py-2 pr-3 text-right text-slate-200">
                            {sb.metrics.avg_r.toFixed(2)}R
                          </td>
                          <td className="py-2 pr-3 text-right text-amber-400">
                            -{sb.metrics.max_drawdown_pct.toFixed(2)}%
                          </td>
                          <td
                            className={`py-2 pr-3 text-right ${
                              sb.metrics.net_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {sb.metrics.net_return_pct >= 0 ? '+' : ''}
                            {sb.metrics.net_return_pct.toFixed(2)}%
                          </td>
                          <td
                            className={`py-2 text-right font-semibold ${
                              sb.metrics.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {sb.metrics.net_pnl >= 0 ? '+' : ''}${sb.metrics.net_pnl.toFixed(2)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            {/* Yıllık Kırılım Tablosu */}
            {selectedRes && displayedYearly.length > 0 && (
              <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 overflow-x-auto">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-2.5">
                  Yıllık Performans Kırılımı — {selectedRes.strategy_name}
                  {isMultiResult && activeSymbolFilter !== 'ALL' ? ` (${activeSymbolFilter})` : ''}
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
                    {displayedYearly.map((y) => (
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

            {/* Seçili Strateji Ortak Grafik Paneli & Etiket Sekmeli İşlem Geçmişi */}
            {selectedRes && (() => {
              const allStratTrades = displayedTrades;
              const runTags = result.run_tags || [];
              const tagColorMap: Record<string, string> = {};
              for (const rt of runTags) tagColorMap[rt.name] = rt.color;

              // Aktif etiket sekmesine göre filtrele
              const tradesList = allStratTrades.filter((t) => {
                const tgs = t.tags || [];
                if (activeTagTab === 'ALL') return true;
                if (activeTagTab === 'TAGGED') return tgs.length > 0;
                if (activeTagTab === 'UNTAGGED') return tgs.length === 0;
                return tgs.includes(activeTagTab);
              });

              const selIdx = selectedTrade
                ? tradesList.findIndex(
                    (t) =>
                      (t.trade_uid && selectedTrade.trade_uid && t.trade_uid === selectedTrade.trade_uid) ||
                      t.id === selectedTrade.id
                  )
                : tradesList.length - 1;
              const currentTr = selIdx >= 0 ? tradesList[selIdx] : selectedTrade;
              const activeChartSym = currentTr?.symbol || chartSymbol || result.primary_symbol || result.symbol;
              const digits = inferDigits(activeChartSym);
              const chartTrades = allStratTrades.filter((t) => !t.symbol || t.symbol === chartSymbol);
              const durHours = currentTr
                ? Math.max(1, Math.round((currentTr.exit_time - currentTr.entry_time) / 3600))
                : 0;
              const stratMetaForSelected = strategies.find((s) => s.id === selectedRes.strategy_id);
              const activeDecisionTf = (
                currentTr?.timeframe ||
                chartTimeframe ||
                selectedRes.timeframe ||
                result.primary_timeframe ||
                '1h'
              ).toLowerCase();
              const stratDefaultTf = (
                stratMetaForSelected?.default_timeframe ||
                stratMetaForSelected?.recommended_timeframe ||
                activeDecisionTf
              ).toLowerCase();

              // Etiket sekmesi mini performans özeti
              const tabNetPnl = tradesList.reduce((acc, t) => acc + t.pnl, 0);
              const tabWins = tradesList.filter((t) => t.pnl > 0).length;
              const tabWr = tradesList.length > 0 ? (tabWins / tradesList.length) * 100 : 0;
              const tabAvgR =
                tradesList.length > 0
                  ? tradesList.reduce((acc, t) => acc + t.r_multiple, 0) / tradesList.length
                  : 0;

              return (
                <>
                  {/* Canlı Kokpit ile Birebir Ortak Grafik Paneli (Tam Ekran + Strateji Katman Çubuğu) */}
                  <StrategyChartPanel
                    chartKey={`${chartWindowKey}-${chartStrategyId || selectedRes.strategy_id}-${activeDecisionTf}`}
                    strategyId={selectedRes.strategy_id}
                    strategyName={selectedRes.strategy_name}
                    timeframe={activeDecisionTf}
                    strategyDefaultTimeframe={stratDefaultTf}
                    bars={chartBars}
                    overlays={chartOverlays}
                    backtestTrades={chartTrades}
                    selectedTrade={
                      currentTr && (!currentTr.symbol || currentTr.symbol === chartSymbol)
                        ? currentTr
                        : null
                    }
                    showAllTrades={showAllTrades}
                    focusTrade={
                      currentTr && (!currentTr.symbol || currentTr.symbol === chartSymbol)
                        ? currentTr
                        : null
                    }
                    digits={digits}
                    timezone={timezone}
                    sourceLabel={result.data_health?.price_basis || result.source}
                    height={460}
                    headerLeft={
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-semibold text-white">
                          {selectedRes.strategy_name}
                        </span>
                        <span className="font-num rounded bg-blue-500/15 border border-blue-500/30 px-2 py-0.5 text-[11px] font-semibold text-blue-300">
                          {chartSymbol}
                        </span>
                        <span className="font-num rounded bg-cyan-500/15 border border-cyan-500/30 px-2 py-0.5 text-[11px] font-semibold text-cyan-300">
                          {activeDecisionTf.toUpperCase()}
                        </span>
                        <span className="font-num rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                          {tradesList.length} işlem
                        </span>
                      </div>
                    }
                    headerExtra={
                      <div className="flex flex-wrap items-center gap-2">
                        <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={showAllTrades}
                            onChange={(e) => setShowAllTrades(e.target.checked)}
                            className="accent-blue-500"
                          />
                          Diğer İşlemler
                        </label>

                        {tradesList.length > 0 && (
                          <div className="inline-flex items-center rounded-lg border border-slate-800 bg-[#070b12]">
                            <button
                              type="button"
                              disabled={selIdx <= 0}
                              onClick={() => selIdx > 0 && handleSelectTrade(tradesList[selIdx - 1])}
                              className="inline-flex items-center gap-0.5 px-2 py-1 text-[11px] text-slate-300 hover:text-white disabled:opacity-35"
                              title="Önceki İşlem"
                            >
                              <ChevronLeft className="h-3.5 w-3.5" />
                              Önceki
                            </button>
                            <span className="font-num border-x border-slate-800 px-2 py-1 text-[11px] text-blue-300">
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
                              className="inline-flex items-center gap-0.5 px-2 py-1 text-[11px] text-slate-300 hover:text-white disabled:opacity-35"
                              title="Sonraki İşlem"
                            >
                              Sonraki
                              <ChevronRight className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        )}
                      </div>
                    }
                    subHeader={
                      currentTr ? (
                        <div className="border-b border-slate-800/70 bg-[#080d17] px-3.5 py-2 space-y-2 text-xs">
                          {/* Satır 1: İşlem Özeti + Unik UID + AI Analiz Aksiyonları */}
                          <div className="flex flex-wrap items-center justify-between gap-2">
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
                              {currentTr.trade_uid && (
                                <button
                                  type="button"
                                  onClick={() => handleCopyUid(currentTr.trade_uid!)}
                                  className="font-num inline-flex items-center gap-1 rounded border border-slate-700/80 bg-slate-900 px-2 py-0.5 text-[10px] text-slate-300 hover:border-blue-500 hover:text-white"
                                  title="Unik işlem kimliğini kopyala"
                                >
                                  <span>{currentTr.trade_uid}</span>
                                  <Copy className="h-2.5 w-2.5 text-slate-400" />
                                </button>
                              )}
                              <span className="font-num text-[11px] text-slate-300">
                                Giriş <b className="text-blue-300">{currentTr.entry_price.toFixed(digits)}</b> → Çıkış{' '}
                                <b className={currentTr.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                                  {currentTr.exit_price.toFixed(digits)}
                                </b>
                              </span>
                              <span className="font-num text-[10px] text-slate-500">
                                ({durHours}s · {currentTr.hold_bars ?? '-'} mum)
                              </span>
                              <span className="text-[11px] text-slate-400">· {currentTr.reason}</span>
                            </div>

                            <div className="flex flex-wrap items-center gap-2 font-num text-[11px]">
                              <span className="text-rose-400">SL: {currentTr.stop_loss.toFixed(digits)}</span>
                              <span className="text-emerald-400">TP: {currentTr.take_profit.toFixed(digits)}</span>
                              {currentTr.mfe_r != null && currentTr.mae_r != null && (
                                <span
                                  className="rounded border border-slate-800 bg-[#0d1320] px-1.5 py-0.5 text-[10px] text-slate-300"
                                  title="İşlem süresince görülen en iyi (MFE) ve en kötü (MAE) R"
                                >
                                  MFE <b className="text-emerald-400">+{currentTr.mfe_r}R</b> / MAE{' '}
                                  <b className="text-rose-400">{currentTr.mae_r}R</b>
                                </span>
                              )}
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
                              {currentTr.trade_uid && (
                                <div className="inline-flex items-center gap-1 ml-1">
                                  <button
                                    type="button"
                                    onClick={() => handleShareTradeLink(currentTr)}
                                    className="font-sans inline-flex items-center gap-1 rounded-md border border-blue-500/40 bg-blue-500/15 px-2 py-0.5 text-[10px] font-semibold text-blue-200 hover:bg-blue-500/25"
                                    title="Bu backtest işleminin doğrudan paylaşılabilir bağlantısını kopyala"
                                  >
                                    <Link2 className="h-3 w-3" />
                                    Linki Paylaş
                                  </button>
                                  <button
                                    type="button"
                                    disabled={loadingDossierUid === currentTr.trade_uid}
                                    onClick={() => handleCopyAiPrompt(currentTr.trade_uid!, false)}
                                    className="font-sans inline-flex items-center gap-1 rounded-md border border-purple-500/40 bg-purple-500/15 px-2 py-0.5 text-[10px] font-semibold text-purple-200 hover:bg-purple-500/25 disabled:opacity-50"
                                    title="OHLCV + kurulum anatomisi + MFE/MAE içeren hazır AI analiz promptunu panoya kopyala"
                                  >
                                    <Sparkles className="h-3 w-3" />
                                    {loadingDossierUid === currentTr.trade_uid ? '...' : 'AI Paketi Kopyala'}
                                  </button>
                                  <button
                                    type="button"
                                    disabled={loadingDossierUid === currentTr.trade_uid}
                                    onClick={() => handleCopyAiPrompt(currentTr.trade_uid!, true)}
                                    className="font-sans inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] text-slate-300 hover:border-blue-500 hover:text-white disabled:opacity-50"
                                    title="AI analiz paketini önizle"
                                  >
                                    <FileText className="h-3 w-3" />
                                    Önizle
                                  </button>
                                </div>
                              )}
                            </div>
                          </div>

                          {/* Satır 2: Seçili İşlem Hızlı Etiketleme & Kısa Not */}
                          {currentTr.trade_uid && (
                            <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-slate-800/60">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Tag className="h-3 w-3 text-slate-500" />
                                {runTags.length === 0 ? (
                                  <span className="text-[10px] text-slate-500">
                                    Hızlı etiket için aşağıdan &ldquo;+ Etiket&rdquo; ekleyin veya hazır seçin:
                                  </span>
                                ) : null}
                                {(runTags.length > 0 ? runTags : QUICK_TAG_PRESETS.slice(0, 4)).map((rt) => {
                                  const active = (currentTr.tags || []).includes(rt.name);
                                  const cls = TAG_COLOR_STYLES[rt.color] || TAG_COLOR_STYLES.blue;
                                  return (
                                    <button
                                      key={rt.name}
                                      type="button"
                                      disabled={savingAnn}
                                      onClick={() => handleToggleTradeTag(currentTr, rt.name)}
                                      className={`rounded-full border px-2 py-0.5 text-[10px] font-medium transition ${
                                        active
                                          ? cls
                                          : 'border-slate-800 bg-[#0d1320] text-slate-400 hover:border-slate-600 hover:text-slate-200'
                                      }`}
                                    >
                                      {active ? '✓ ' : '+ '}
                                      {rt.name}
                                    </button>
                                  );
                                })}
                              </div>

                              <div className="flex items-center gap-1.5">
                                <input
                                  value={noteDraft}
                                  onChange={(e) => setNoteDraft(e.target.value)}
                                  onKeyDown={(e) => {
                                    if (e.key === 'Enter') {
                                      e.preventDefault();
                                      void handleSaveTradeNote(currentTr);
                                    }
                                  }}
                                  placeholder="İşlem notu ekle..."
                                  className="w-48 sm:w-64 rounded border border-slate-800 bg-[#070b12] px-2 py-0.5 text-[11px] text-slate-200 placeholder:text-slate-600 focus:border-blue-500 focus:outline-none"
                                />
                                <button
                                  type="button"
                                  disabled={savingAnn || noteDraft === (currentTr.note || '')}
                                  onClick={() => handleSaveTradeNote(currentTr)}
                                  className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] text-slate-300 hover:border-emerald-500 hover:text-emerald-300 disabled:opacity-40"
                                >
                                  Not Kaydet
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      ) : undefined
                    }
                  />

                  {/* İşlem Geçmişi & Backtest'e Özel Etiket Sekmeleri */}
                  <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-3 overflow-x-auto">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                        İşlem Geçmişi — {selectedRes.strategy_name}
                        {isMultiResult && activeSymbolFilter !== 'ALL' ? ` · ${activeSymbolFilter}` : ''} ({tradesList.length} / {allStratTrades.length})
                      </h3>

                      <button
                        type="button"
                        onClick={() => setNewTagOpen((o) => !o)}
                        className="inline-flex items-center gap-1 rounded-md border border-blue-500/40 bg-blue-500/10 px-2.5 py-1 text-[11px] font-medium text-blue-300 hover:bg-blue-500/20"
                      >
                        <Plus className="h-3 w-3" />
                        Etiket Sekmesi Ekle
                      </button>
                    </div>

                    {/* Yeni Özel Etiket Sekmesi Oluşturucu */}
                    {newTagOpen && (
                      <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5 space-y-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <input
                            value={newTagName}
                            onChange={(e) => setNewTagName(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                e.preventDefault();
                                void handleCreateRunTag(newTagName, newTagColor);
                              }
                            }}
                            placeholder="Yeni etiket adı (örn. Asya Seansı, İkinci Retest)"
                            className="flex-1 min-w-[180px] rounded border border-slate-700 bg-[#070b12] px-2.5 py-1 text-xs text-slate-100 focus:border-blue-500 focus:outline-none"
                          />
                          <div className="flex items-center gap-1">
                            {Object.keys(TAG_COLOR_STYLES).map((clr) => (
                              <button
                                key={clr}
                                type="button"
                                onClick={() => setNewTagColor(clr)}
                                className={`h-5 w-5 rounded-full border-2 transition ${
                                  clr === 'blue'
                                    ? 'bg-blue-500'
                                    : clr === 'emerald'
                                      ? 'bg-emerald-500'
                                      : clr === 'rose'
                                        ? 'bg-rose-500'
                                        : clr === 'amber'
                                          ? 'bg-amber-500'
                                          : clr === 'purple'
                                            ? 'bg-purple-500'
                                            : 'bg-cyan-500'
                                } ${newTagColor === clr ? 'border-white scale-110' : 'border-transparent opacity-60'}`}
                                title={clr}
                              />
                            ))}
                          </div>
                          <button
                            type="button"
                            disabled={!newTagName.trim()}
                            onClick={() => handleCreateRunTag(newTagName, newTagColor)}
                            className="rounded-md bg-blue-600 px-3 py-1 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
                          >
                            Ekle
                          </button>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                          <span className="text-slate-500">Hazır Şablonlar:</span>
                          {QUICK_TAG_PRESETS.filter((p) => !runTags.some((rt) => rt.name === p.name)).map((p) => (
                            <button
                              key={p.name}
                              type="button"
                              onClick={() => handleCreateRunTag(p.name, p.color)}
                              className={`rounded-full border px-2 py-0.5 hover:brightness-125 ${TAG_COLOR_STYLES[p.color]}`}
                            >
                              + {p.name}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Backtest'e Özel Etiket Sekmeleri */}
                    <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-800/80 pb-2.5">
                      {(
                        [
                          { id: 'ALL', label: 'Tümü', count: allStratTrades.length },
                          {
                            id: 'TAGGED',
                            label: 'Etiketli',
                            count: allStratTrades.filter((t) => (t.tags || []).length > 0).length,
                          },
                          {
                            id: 'UNTAGGED',
                            label: 'Etiketsiz',
                            count: allStratTrades.filter((t) => (t.tags || []).length === 0).length,
                          },
                        ] as const
                      ).map((tab) => (
                        <button
                          key={tab.id}
                          type="button"
                          onClick={() => setActiveTagTab(tab.id)}
                          className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
                            activeTagTab === tab.id
                              ? 'border-blue-500/60 bg-blue-600 text-white'
                              : 'border-slate-800 bg-[#090e18] text-slate-400 hover:text-white'
                          }`}
                        >
                          <span>{tab.label}</span>
                          <span className="font-num text-[10px] opacity-80">{tab.count}</span>
                        </button>
                      ))}

                      {runTags.map((rt) => {
                        const cnt = allStratTrades.filter((t) => (t.tags || []).includes(rt.name)).length;
                        const isActive = activeTagTab === rt.name;
                        const clrCls = TAG_COLOR_STYLES[rt.color] || TAG_COLOR_STYLES.blue;
                        return (
                          <div
                            key={rt.name}
                            className={`inline-flex items-center rounded-lg border text-[11px] font-medium transition ${
                              isActive
                                ? `${clrCls} ring-1 ring-white/25`
                                : 'border-slate-800 bg-[#090e18] text-slate-300 hover:border-slate-600'
                            }`}
                          >
                            <button
                              type="button"
                              onClick={() => setActiveTagTab(rt.name)}
                              className="inline-flex items-center gap-1.5 px-2.5 py-1"
                            >
                              <span>{rt.name}</span>
                              <span className="font-num text-[10px] opacity-80">{cnt}</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteRunTag(rt.name)}
                              className="pr-1.5 pl-0.5 text-slate-500 hover:text-rose-400"
                              title={`"${rt.name}" etiket sekmesini kaldır`}
                            >
                              <X className="h-3 w-3" />
                            </button>
                          </div>
                        );
                      })}
                    </div>

                    {/* Aktif Etiket Sekmesi Mini Performans Özeti */}
                    {activeTagTab !== 'ALL' && tradesList.length > 0 && (
                      <div className="flex flex-wrap items-center gap-4 rounded-lg border border-slate-800 bg-[#090e18] px-3 py-1.5 text-[11px] font-num">
                        <span className="font-sans text-slate-400">
                          Sekme Özeti (<b className="text-slate-200">{activeTagTab}</b>):
                        </span>
                        <span className="text-slate-300">{tradesList.length} işlem</span>
                        <span className="text-blue-300">WR %{tabWr.toFixed(1)}</span>
                        <span className={tabNetPnl >= 0 ? 'text-emerald-400 font-semibold' : 'text-rose-400 font-semibold'}>
                          Net {tabNetPnl >= 0 ? '+' : ''}${tabNetPnl.toFixed(2)}
                        </span>
                        <span className="text-slate-300">Ort. {tabAvgR.toFixed(2)}R</span>
                      </div>
                    )}

                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-slate-800 text-[11px] text-slate-500">
                          <th className="py-2 pr-2"># / UID</th>
                          {isMultiResult && <th className="py-2 pr-3">Parite</th>}
                          <th className="py-2 pr-3">Tarih ({getTimezoneShortLabel(timezone)})</th>
                          <th className="py-2 pr-3">Yön</th>
                          <th className="py-2 pr-3 text-right">Giriş / Çıkış</th>
                          <th className="py-2 pr-3">Neden</th>
                          <th className="py-2 pr-3">Etiketler</th>
                          <th className="py-2 pr-3 text-right">R (MFE)</th>
                          <th className="py-2 pr-3 text-right">Net PnL</th>
                          <th className="py-2 text-right">AI</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/50 font-num">
                        {tradesList
                          .slice(-200)
                          .reverse()
                          .map((t) => {
                            const isSel =
                              (currentTr?.trade_uid && t.trade_uid && currentTr.trade_uid === t.trade_uid) ||
                              currentTr?.id === t.id;
                            return (
                              <tr
                                key={t.trade_uid || t.id}
                                onClick={() => handleSelectTrade(t)}
                                className={`cursor-pointer transition ${
                                  isSel
                                    ? 'bg-blue-500/15 ring-1 ring-inset ring-blue-500/40'
                                    : 'hover:bg-slate-800/35'
                                }`}
                              >
                                <td className="py-2 pr-2">
                                  <div className="text-slate-300">#{t.id}</div>
                                  {t.timeframe && (
                                    <div className="text-[9px] text-cyan-400/80">{t.timeframe.toUpperCase()}</div>
                                  )}
                                </td>
                                {isMultiResult && (
                                  <td className="py-2 pr-3 font-sans font-semibold text-cyan-300">
                                    {t.symbol}
                                  </td>
                                )}
                                <td className="py-2 pr-3 text-slate-400 whitespace-nowrap">
                                  {formatDateTimeInTz(t.entry_time, timezone)}
                                </td>
                                <td className="py-2 pr-3">
                                  <span className={t.direction === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}>
                                    {t.direction}
                                  </span>
                                </td>
                                <td className="py-2 pr-3 text-right text-slate-200 whitespace-nowrap">
                                  {t.entry_price} → <span className="text-slate-400">{t.exit_price}</span>
                                </td>
                                <td className="py-2 pr-3 font-sans text-slate-400">{t.exit_reason}</td>
                                <td className="py-2 pr-3 font-sans">
                                  <div className="flex flex-wrap items-center gap-1">
                                    {(t.tags || []).map((tg) => (
                                      <span
                                        key={tg}
                                        className={`rounded-full border px-1.5 py-0.5 text-[9px] ${
                                          TAG_COLOR_STYLES[tagColorMap[tg] || 'blue']
                                        }`}
                                      >
                                        {tg}
                                      </span>
                                    ))}
                                    {t.note && (
                                      <span
                                        className="rounded bg-slate-800 px-1 py-0.5 text-[9px] text-slate-400"
                                        title={t.note}
                                      >
                                        Not
                                      </span>
                                    )}
                                  </div>
                                </td>
                                <td className="py-2 pr-3 text-right whitespace-nowrap">
                                  <span className="text-slate-200">{t.r_multiple}R</span>
                                  {t.mfe_r != null && (
                                    <div className="text-[9px] text-emerald-400/80">+{t.mfe_r}R</div>
                                  )}
                                </td>
                                <td
                                  className={`py-2 pr-3 text-right font-semibold whitespace-nowrap ${
                                    t.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'
                                  }`}
                                >
                                  {t.pnl >= 0 ? '+' : ''}${t.pnl.toFixed(2)}
                                </td>
                                <td
                                  className="py-2 text-right whitespace-nowrap"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  {t.trade_uid && (
                                    <div className="inline-flex items-center gap-1">
                                      <button
                                        type="button"
                                        onClick={() => handleShareTradeLink(t)}
                                        className="rounded border border-blue-500/35 bg-blue-500/10 p-1 text-blue-300 hover:bg-blue-500/25"
                                        title="İşlem paylaşım linkini kopyala"
                                      >
                                        <Link2 className="h-3 w-3" />
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => handleCopyUid(t.trade_uid!)}
                                        className="rounded border border-slate-800 p-1 text-slate-400 hover:border-blue-500 hover:text-white"
                                        title={`UID kopyala: ${t.trade_uid}`}
                                      >
                                        <Copy className="h-3 w-3" />
                                      </button>
                                      <button
                                        type="button"
                                        disabled={loadingDossierUid === t.trade_uid}
                                        onClick={() => handleCopyAiPrompt(t.trade_uid!, false)}
                                        className="rounded border border-purple-500/35 bg-purple-500/10 p-1 text-purple-300 hover:bg-purple-500/25 disabled:opacity-40"
                                        title="AI analiz paketini kopyala"
                                      >
                                        <Sparkles className="h-3 w-3" />
                                      </button>
                                    </div>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        {tradesList.length === 0 && (
                          <tr>
                            <td colSpan={isMultiResult ? 10 : 9} className="py-6 text-center font-sans text-slate-500">
                              {activeTagTab === 'ALL'
                                ? 'Bu pencerede giriş şartlarını karşılayan işlem oluşmadı.'
                                : `"${activeTagTab}" sekmesinde henüz işlem yok.`}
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

      {/* AI İşlem Analiz Paketi (Dossier) Önizleme Modalı */}
      {dossierModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
          onClick={() => setDossierModal(null)}
        >
          <div
            className="w-full max-w-3xl max-h-[86vh] flex flex-col rounded-xl border border-slate-700 bg-[#0d1320] overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <div>
                <div className="flex items-center gap-2 text-sm font-semibold text-white">
                  <Sparkles className="h-4 w-4 text-purple-400" />
                  AI İşlem Analiz Paketi
                </div>
                <div className="font-num text-[11px] text-cyan-300 mt-0.5">
                  {dossierModal.dossier.trade_uid} · {dossierModal.dossier.symbol} ·{' '}
                  {dossierModal.dossier.timeframe.toUpperCase()} · {dossierModal.dossier.sl_tp_policy}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={async () => {
                    await navigator.clipboard.writeText(dossierModal.ai_prompt);
                    showToast('AI analiz promptu panoya kopyalandı');
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-purple-500"
                >
                  <Copy className="h-3.5 w-3.5" />
                  Tüm Promptu Kopyala
                </button>
                <button
                  type="button"
                  onClick={() => setDossierModal(null)}
                  className="rounded-lg border border-slate-700 p-1.5 text-slate-400 hover:text-white"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="p-4 overflow-y-auto space-y-3">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-num">
                <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
                  <div className="text-[10px] font-sans text-slate-500">Sonuç / R</div>
                  <div className={dossierModal.dossier.trade.pnl >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}>
                    {dossierModal.dossier.trade.pnl >= 0 ? '+' : ''}${dossierModal.dossier.trade.pnl.toFixed(2)} ({dossierModal.dossier.trade.r_multiple}R)
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
                  <div className="text-[10px] font-sans text-slate-500">MFE / MAE</div>
                  <div>
                    <span className="text-emerald-400">+{dossierModal.dossier.trade.mfe_r ?? '-'}R</span>
                    <span className="text-slate-600"> / </span>
                    <span className="text-rose-400">{dossierModal.dossier.trade.mae_r ?? '-'}R</span>
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
                  <div className="text-[10px] font-sans text-slate-500">Planlanan R:R / Risk</div>
                  <div className="text-slate-200">
                    {dossierModal.dossier.trade.planned_rr}R ({dossierModal.dossier.trade.risk_pips}p)
                  </div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
                  <div className="text-[10px] font-sans text-slate-500">OHLCV Penceresi</div>
                  <div className="text-cyan-300">{dossierModal.dossier.ohlcv_window.length} mum</div>
                </div>
              </div>

              <pre className="rounded-lg border border-slate-800 bg-[#070b12] p-3 text-[11px] font-num text-slate-300 whitespace-pre-wrap overflow-x-auto max-h-[48vh]">
                {dossierModal.ai_prompt}
              </pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
