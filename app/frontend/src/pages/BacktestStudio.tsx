import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BarChart3,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Link2,
  Search,
  Tag,
} from 'lucide-react';
import { AiDossierActions } from '../components/AiDossierActions';
import { AiDossierModal } from '../components/AiDossierModal';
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
import type { ChartTimezoneId } from '../utils/timezone';

import {
  DEFAULT_RISK_CFG,
  QUICK_TAG_PRESETS,
  SINYALCI_FIVE,
  TAG_COLOR_STYLES,
  inferDigits,
} from './backtest/backtestHelpers';
import { BacktestConfigSidebar } from './backtest/BacktestConfigSidebar';
import {
  BacktestHistoryDropdown,
  type BacktestHistoryItem,
} from './backtest/BacktestHistoryDropdown';
import { BacktestSummaryTables } from './backtest/BacktestSummaryTables';
import { BacktestTradesTable } from './backtest/BacktestTradesTable';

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
  const [riskMap, setRiskMap] = useState<Record<string, StrategyRiskConfig>>({});
  const [activeParamTab, setActiveParamTab] = useState<string>(strategies[0]?.id || '');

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

  const [history, setHistory] = useState<BacktestHistoryItem[]>([]);
  const [loadingHistoryId, setLoadingHistoryId] = useState<string | null>(null);
  const [refreshingHistory, setRefreshingHistory] = useState(false);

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
    const nextRisks: Record<string, StrategyRiskConfig> = {};
    for (const s of strategies) {
      nextParams[s.id] = { ...s.defaults, ...s.current_params };
      nextRisks[s.id] = s.risk_config ? { ...DEFAULT_RISK_CFG, ...s.risk_config } : { ...DEFAULT_RISK_CFG };
    }
    setParamMap(nextParams);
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

  const handleRevertLocalDefaults = (stratMeta: StrategyMeta) => {
    setParamMap((prev) => ({
      ...prev,
      [stratMeta.id]: { ...stratMeta.defaults, ...stratMeta.current_params },
    }));
    setRiskMap((prev) => ({
      ...prev,
      [stratMeta.id]: stratMeta.risk_config
        ? { ...DEFAULT_RISK_CFG, ...stratMeta.risk_config }
        : { ...DEFAULT_RISK_CFG },
    }));
    showToast(`${stratMeta.name.split(' ')[0]} kayıtlı varsayılanlara döndürüldü`);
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
          exitTime: trade.exit_time,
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

  const handleLoadHistoryRun = useCallback(async (runId: string) => {
    setLoadingHistoryId(runId);
    setError(null);
    try {
      const loaded = await api.getBacktestRun(runId);
      setResult(loaded);
      setActiveSymbolFilter('ALL');
      applyStrategyChart(loaded, loaded.results[0], 'ALL');
      showToast(`Geçmiş backtest yüklendi: ${loaded.symbol} (${runId})`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingHistoryId(null);
    }
  }, [applyStrategyChart, showToast]);

  const handleRefreshHistory = useCallback(async () => {
    setRefreshingHistory(true);
    try {
      const hist = await api.listBacktestRuns();
      setHistory(hist.runs);
    } finally {
      setRefreshingHistory(false);
    }
  }, []);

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

  const handleCopyAiPrompt = async (tradeUid: string, openPreview = false): Promise<boolean> => {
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
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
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
      if (!data.run_id) throw new Error('Backtest koşu kimliği bulunamadı');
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
    const savedRisk = activeStratMeta.risk_config
      ? { ...DEFAULT_RISK_CFG, ...activeStratMeta.risk_config }
      : { ...DEFAULT_RISK_CFG };
    const localRisk = riskMap[activeStratMeta.id] || savedRisk;
    return (
      JSON.stringify(localParams) !== JSON.stringify(savedParams) ||
      JSON.stringify(localRisk) !== JSON.stringify(savedRisk)
    );
  }, [activeStratMeta, paramMap, riskMap]);

  const anyStratDirtyCount = useMemo(() => {
    return strategies.filter((s) => {
      const savedParams = { ...s.defaults, ...s.current_params };
      const localParams = paramMap[s.id] || savedParams;
      const savedRisk = s.risk_config
        ? { ...DEFAULT_RISK_CFG, ...s.risk_config }
        : { ...DEFAULT_RISK_CFG };
      const localRisk = riskMap[s.id] || savedRisk;
      return (
        JSON.stringify(localParams) !== JSON.stringify(savedParams) ||
        JSON.stringify(localRisk) !== JSON.stringify(savedRisk)
      );
    }).length;
  }, [strategies, paramMap, riskMap]);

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
      {/* Sol: Akordeon Backtest Yapılandırma Paneli */}
      <div className="lg:col-span-4 xl:col-span-3 flex flex-col gap-3">
        <BacktestConfigSidebar
          symbolOptions={symbolOptions}
          selectedSymbols={selectedSymbols}
          setSelectedSymbols={setSelectedSymbols}
          toggleSymbol={toggleSymbol}
          primarySelectedSymbol={primarySelectedSymbol}
          timeframeMode={timeframeMode}
          setTimeframeMode={setTimeframeMode}
          timeframe={timeframe}
          setTimeframe={setTimeframe}
          source={source}
          setSource={setSource}
          candleAlign={candleAlign}
          setCandleAlign={setCandleAlign}
          years={years}
          setYears={setYears}
          csvFiles={csvFiles}
          csvName={csvName}
          setCsvName={setCsvName}
          handleUploadCsv={handleUploadCsv}
          limit={limit}
          setLimit={setLimit}
          archiveStatuses={archiveStatuses}
          readySelectedCount={readySelectedCount}
          primaryArchiveStatus={primaryArchiveStatus}
          syncingArchive={syncingArchive}
          handleSyncArchive={handleSyncArchive}
          initialBalance={initialBalance}
          setInitialBalance={setInitialBalance}
          riskPct={riskPct}
          setRiskPct={setRiskPct}
          tpR={tpR}
          setTpR={setTpR}
          commissionBps={commissionBps}
          setCommissionBps={setCommissionBps}
          useDynamicSpread={useDynamicSpread}
          setUseDynamicSpread={setUseDynamicSpread}
          useNewsShield={useNewsShield}
          setUseNewsShield={setUseNewsShield}
          killzoneOnly={killzoneOnly}
          setKillzoneOnly={setKillzoneOnly}
          newsEventsCount={newsEventsCount}
          syncingNews={syncingNews}
          onSyncNews={async () => {
            setSyncingNews(true);
            try {
              const r = await api.syncHistoricalNews(4);
              setNewsEventsCount(r.status.events_count);
            } finally {
              setSyncingNews(false);
            }
          }}
          strategies={strategies}
          selectedStrategies={selectedStrategies}
          setSelectedStrategies={setSelectedStrategies}
          toggleStrat={toggleStrat}
          activeStratMeta={activeStratMeta}
          activeParamTab={activeParamTab}
          setActiveParamTab={setActiveParamTab}
          paramMap={paramMap}
          setParamMap={setParamMap}
          riskMap={riskMap}
          setRiskMap={setRiskMap}
          isActiveStratDirty={isActiveStratDirty}
          anyStratDirtyCount={anyStratDirtyCount}
          onRevertLocalDefaults={handleRevertLocalDefaults}
          running={running}
          onRun={handleRun}
        />
      </div>

      {/* Sağ: UID Arama + Geçmiş Açılır Menü + Karşılaştırma Tablosu + Equity Curve + Ortak Grafik + Etiketli İşlemler */}
      <div className="lg:col-span-8 xl:col-span-9 flex flex-col gap-4">
        {/* Üst Hızlı UID İşlem Arama & Geçmiş Backtest Seçici Çubuğu */}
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

          <div className="flex items-center gap-2 shrink-0">
            {toast && (
              <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] text-emerald-300">
                <Check className="h-3 w-3" />
                {toast}
              </span>
            )}
            <BacktestHistoryDropdown
              history={history}
              activeRunId={result?.run_id}
              timezone={timezone}
              loadingRunId={loadingHistoryId}
              refreshing={refreshingHistory}
              onSelectRun={handleLoadHistoryRun}
              onRefreshHistory={handleRefreshHistory}
            />
          </div>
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
            <BacktestSummaryTables
              result={result}
              selectedRes={selectedRes}
              activeResultStrat={activeResultStrat}
              isMultiResult={isMultiResult}
              activeSymbolFilter={activeSymbolFilter}
              displayedComparison={displayedComparison}
              displayedEquityResults={displayedEquityResults}
              displayedYearly={displayedYearly}
              timezone={timezone}
              onSelectSymbolFilter={(sym) => {
                setActiveSymbolFilter(sym);
                applyStrategyChart(result, selectedRes, sym);
              }}
              onSelectStrategyRow={(found) => {
                applyStrategyChart(result, found, activeSymbolFilter);
              }}
            />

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
                                  <AiDossierActions
                                    size="xs"
                                    loading={loadingDossierUid === currentTr.trade_uid}
                                    onCopy={() => handleCopyAiPrompt(currentTr.trade_uid!, false)}
                                    onPreview={() => handleCopyAiPrompt(currentTr.trade_uid!, true)}
                                  />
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
                  <BacktestTradesTable
                    selectedRes={selectedRes}
                    isMultiResult={isMultiResult}
                    activeSymbolFilter={activeSymbolFilter}
                    tradesList={tradesList}
                    allStratTrades={allStratTrades}
                    currentTr={currentTr}
                    loadingDossierUid={loadingDossierUid}
                    runTags={runTags}
                    tagColorMap={tagColorMap}
                    activeTagTab={activeTagTab}
                    setActiveTagTab={setActiveTagTab}
                    newTagOpen={newTagOpen}
                    setNewTagOpen={setNewTagOpen}
                    newTagName={newTagName}
                    setNewTagName={setNewTagName}
                    newTagColor={newTagColor}
                    setNewTagColor={setNewTagColor}
                    timezone={timezone}
                    handleCreateRunTag={handleCreateRunTag}
                    handleDeleteRunTag={handleDeleteRunTag}
                    handleSelectTrade={handleSelectTrade}
                    handleCopyUid={handleCopyUid}
                    handleShareTradeLink={handleShareTradeLink}
                    handleCopyAiPrompt={handleCopyAiPrompt}
                  />
                </>
              );
            })()}
          </>
        )}
      </div>

      <AiDossierModal
        dossierModal={dossierModal}
        onClose={() => setDossierModal(null)}
        onCopyPrompt={async (prompt) => {
          await navigator.clipboard.writeText(prompt);
          showToast('AI analiz promptu panoya kopyalandı');
        }}
      />
    </div>
  );
};
