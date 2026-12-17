import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BarChart3,
  Bot,
  Check,
  Clock,
  History,
  Link2,
  Radar,
  RefreshCw,
  Settings,
  SlidersHorizontal,
  Wifi,
  WifiOff,
} from 'lucide-react';
const AutopilotDesk = lazy(() => import('./pages/AutopilotDesk').then((m) => ({ default: m.AutopilotDesk })));
const BacktestStudio = lazy(() => import('./pages/BacktestStudio').then((m) => ({ default: m.BacktestStudio })));
const LiveCockpit = lazy(() => import('./pages/LiveCockpit').then((m) => ({ default: m.LiveCockpit })));
const MultiScanner = lazy(() => import('./pages/MultiScanner').then((m) => ({ default: m.MultiScanner })));
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const SignalsPage = lazy(() => import('./pages/SignalsPage').then((m) => ({ default: m.SignalsPage })));
const StrategiesPage = lazy(() => import('./pages/StrategiesPage').then((m) => ({ default: m.StrategiesPage })));
import { api } from './services/api';
import { liveWs } from './services/ws';
import {
  buildAutopilotUrl,
  buildLiveUrl,
  buildSignalsUrl,
  buildStrategiesUrl,
  copyShareUrl,
  parseLocationRoute,
  pushUrl,
  type AppRouteState,
  type TabId,
} from './utils/router';
import {
  TIMEZONE_OPTIONS,
  loadSavedTimezone,
  saveTimezone,
  type ChartTimezoneId,
} from './utils/timezone';
import type {
  GlobalSettings,
  InstrumentItem,
  LiveTick,
  OperationsSummary,
  ScannerSnapshot,
  SignalInspectKind,
  StrategyMeta,
} from './types';

export function App() {
  const [initialRoute] = useState<AppRouteState>(() => parseLocationRoute());
  const [route, setRoute] = useState<AppRouteState>(initialRoute);

  const [tab, setTab] = useState<TabId>(initialRoute.tab);
  const [symbol, setSymbol] = useState(initialRoute.symbol || 'XAUUSD');
  const [timeframe, setTimeframe] = useState(initialRoute.timeframe || '15m');
  const [strategyId, setStrategyId] = useState(initialRoute.strategyId || 'bos_fvg_retest');
  const [timezone, setTimezone] = useState<ChartTimezoneId>(() => loadSavedTimezone());

  const handleTimezoneChange = (next: ChartTimezoneId) => {
    setTimezone(next);
    saveTimezone(next);
  };

  const [wsConnected, setWsConnected] = useState(false);
  const [watchlist, setWatchlist] = useState<InstrumentItem[]>([]);
  const [strategies, setStrategies] = useState<StrategyMeta[]>([]);
  const [globalSettings, setGlobalSettings] = useState<GlobalSettings | null>(null);
  const [strategiesSubTab, setStrategiesSubTab] = useState<'catalog' | 'notes' | 'global'>(
    initialRoute.strategiesSubTab || 'catalog'
  );
  const [autopilotSubTab, setAutopilotSubTab] = useState<'closed' | 'events'>(
    initialRoute.autopilotSubTab || 'closed'
  );
  const [tfInitialized, setTfInitialized] = useState(Boolean(initialRoute.timeframe));
  const [summary, setSummary] = useState<OperationsSummary | null>(null);
  const [scannerSnap, setScannerSnap] = useState<ScannerSnapshot | null>(null);
  const [liveTicks, setLiveTicks] = useState<Record<string, LiveTick>>({});
  const [updateCount, setUpdateCount] = useState<number>(0);
  const [copiedHeaderLink, setCopiedHeaderLink] = useState(false);

  // Tarayıcı Geri / İleri (popstate) senkronizasyonu
  useEffect(() => {
    const onPopState = () => {
      const parsed = parseLocationRoute();
      setRoute(parsed);
      setTab(parsed.tab);
      if (parsed.tab === 'live') {
        if (parsed.symbol) setSymbol(parsed.symbol);
        if (parsed.timeframe) setTimeframe(parsed.timeframe);
        if (parsed.strategyId) setStrategyId(parsed.strategyId);
      } else if (parsed.tab === 'strategies' && parsed.strategiesSubTab) {
        setStrategiesSubTab(parsed.strategiesSubTab);
      } else if (parsed.tab === 'autopilot' && parsed.autopilotSubTab) {
        setAutopilotSubTab(parsed.autopilotSubTab);
      }
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const navigateTab = useCallback(
    (nextTab: TabId) => {
      setTab(nextTab);
      let url = '/';
      if (nextTab === 'live') {
        url = buildLiveUrl(symbol, timeframe, strategyId);
      } else if (nextTab === 'signals') {
        url = buildSignalsUrl(route.signalKind, route.signalRef);
      } else if (nextTab === 'scanner') {
        url = '/scanner';
      } else if (nextTab === 'strategies') {
        url = buildStrategiesUrl(
          strategiesSubTab,
          strategiesSubTab === 'notes' ? route.selectedNoteId : route.selectedCatalogStrategyId
        );
      } else if (nextTab === 'autopilot') {
        url = buildAutopilotUrl(autopilotSubTab);
      } else if (nextTab === 'backtest') {
        url =
          route.tab === 'backtest' && window.location.pathname.startsWith('/backtest')
            ? `${window.location.pathname}${window.location.search}`
            : '/backtest';
      } else if (nextTab === 'settings') {
        url = '/settings';
      }
      pushUrl(url);
      setRoute(parseLocationRoute(url.split('?')[0], url.includes('?') ? `?${url.split('?')[1]}` : ''));
    },
    [
      symbol,
      timeframe,
      strategyId,
      route.signalKind,
      route.signalRef,
      route.selectedCatalogStrategyId,
      route.selectedNoteId,
      route.tab,
      strategiesSubTab,
      autopilotSubTab,
    ]
  );

  const loadWatchlist = useCallback(async () => {
    try {
      const res = await api.getWatchlist();
      setWatchlist(res.items);
    } catch {
      // ignore initial boot error
    }
  }, []);

  const loadStrategies = useCallback(async () => {
    try {
      const res = await api.getStrategies(true);
      setStrategies(res.strategies);
      if (res.global_settings) {
        setGlobalSettings(res.global_settings);
      }
      const activeList = res.strategies.filter((s) => s.enabled);
      const pool = activeList.length > 0 ? activeList : res.strategies;
      if (pool.length > 0) {
        setStrategyId((prev) => {
          const active = pool.find((s) => s.id === prev) || pool[0];
          const recTf = active.default_timeframe || active.recommended_timeframe;
          if (!tfInitialized && recTf) {
            setTimeframe(recTf);
            setTfInitialized(true);
          }
          return active.id;
        });
      }
    } catch {
      // ignore
    }
  }, [tfInitialized]);

  const loadSummary = useCallback(async () => {
    try {
      const s = await api.getSummary();
      setSummary(s);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    loadWatchlist();
    loadStrategies();
    loadSummary();
    api
      .checkSystemUpdates(false)
      .then((res) => {
        if (res.update_available) {
          setUpdateCount(Math.max(1, res.ahead_by || 1));
        }
      })
      .catch(() => {
        // ignore silent update check failure
      });

    const unsub = liveWs.subscribe((event, data) => {
      if (event === '_status') {
        setWsConnected(Boolean((data as { connected?: boolean })?.connected));
      } else if (event === 'hello') {
        const d = data as { summary?: OperationsSummary };
        if (d.summary) setSummary(d.summary);
      } else if (event === 'market_tick') {
        const batch = (data as { ticks?: Record<string, LiveTick> })?.ticks;
        if (batch) {
          setLiveTicks((prev) => ({ ...prev, ...batch }));
        }
      } else if (event === 'scanner_tick') {
        setScannerSnap(data as ScannerSnapshot);
      } else if (event === 'positions_tick') {
        const d = data as { summary?: OperationsSummary };
        if (d.summary) setSummary(d.summary);
        else loadSummary();
      } else if (event === 'signals_tick') {
        loadSummary();
      }
    });

    liveWs.connect();
    return () => {
      unsub();
      liveWs.disconnect();
    };
  }, [loadWatchlist, loadStrategies, loadSummary]);

  // Canlı Takip URL senkronizasyonu
  useEffect(() => {
    if (tab === 'live') {
      pushUrl(buildLiveUrl(symbol, timeframe, strategyId), true);
    }
  }, [tab, symbol, timeframe, strategyId]);

  const handleSelectSymbol = useCallback(
    (sym: string) => {
      setSymbol(sym);
      if (tab === 'live') {
        pushUrl(buildLiveUrl(sym, timeframe, strategyId));
      }
    },
    [tab, timeframe, strategyId]
  );

  const handleSelectTimeframe = useCallback(
    (tf: string) => {
      setTimeframe(tf);
      if (tab === 'live') {
        pushUrl(buildLiveUrl(symbol, tf, strategyId));
      }
    },
    [tab, symbol, strategyId]
  );

  const handleSelectStrategy = useCallback(
    (sid: string) => {
      setStrategyId(sid);
      const found = strategies.find((s) => s.id === sid);
      const recTf = found?.default_timeframe || found?.recommended_timeframe || timeframe;
      if (recTf) {
        setTimeframe(recTf);
      }
      if (tab === 'live') {
        pushUrl(buildLiveUrl(symbol, recTf, sid));
      }
    },
    [strategies, tab, symbol, timeframe]
  );

  const openStrategiesTab = useCallback((sub: 'catalog' | 'notes' | 'global' = 'catalog') => {
    setStrategiesSubTab(sub);
    setTab('strategies');
    const url = buildStrategiesUrl(sub);
    pushUrl(url);
    setRoute({ tab: 'strategies', strategiesSubTab: sub });
  }, []);

  const openInLive = useCallback(
    (sym: string, sid: string, tf?: string) => {
      const found = strategies.find((s) => s.id === sid);
      const nextTf = tf || found?.default_timeframe || found?.recommended_timeframe || timeframe;
      setSymbol(sym);
      setStrategyId(sid);
      setTimeframe(nextTf);
      setTab('live');
      const url = buildLiveUrl(sym, nextTf, sid);
      pushUrl(url);
      setRoute({ tab: 'live', symbol: sym, timeframe: nextTf, strategyId: sid });
    },
    [strategies, timeframe]
  );

  const openSignalRecord = useCallback(
    (
      kind: SignalInspectKind,
      ref: string,
      opts?: {
        strategyId?: string | null;
        ownStrategyId?: string | null;
        timeframe?: string | null;
        ownTimeframe?: string | null;
        replace?: boolean;
      }
    ) => {
      setTab('signals');
      const url = buildSignalsUrl(kind, ref, opts);
      pushUrl(url, Boolean(opts?.replace));
      const [pathPart, qsPart] = url.split('?');
      setRoute(parseLocationRoute(pathPart, qsPart ? `?${qsPart}` : ''));
    },
    []
  );

  const handleCopyCurrentRoute = async () => {
    await copyShareUrl();
    setCopiedHeaderLink(true);
    window.setTimeout(() => setCopiedHeaderLink(false), 1800);
  };

  const activeStrategies = strategies.filter((s) => s.enabled);
  const usableStrategies = activeStrategies.length > 0 ? activeStrategies : strategies;
  const signalsBadgeCount =
    (summary?.open_positions_count || 0) + (summary?.active_signals_count || 0);

  const navItems: Array<{ id: TabId; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: 'live', label: 'Canlı Takip', icon: <Activity className="h-4 w-4" /> },
    {
      id: 'scanner',
      label: 'Çoklu Tarama',
      icon: <Radar className="h-4 w-4" />,
      badge: scannerSnap?.signals_count || undefined,
    },
    {
      id: 'autopilot',
      label: 'Otopilot',
      icon: <Bot className="h-4 w-4" />,
      badge: summary?.open_positions_count || undefined,
    },
    {
      id: 'signals',
      label: 'Sinyaller',
      icon: <History className="h-4 w-4" />,
      badge: signalsBadgeCount || undefined,
    },
    { id: 'backtest', label: 'Backtest', icon: <BarChart3 className="h-4 w-4" /> },
    {
      id: 'strategies',
      label: 'Stratejiler',
      icon: <SlidersHorizontal className="h-4 w-4" />,
      badge: activeStrategies.length || undefined,
    },
    {
      id: 'settings',
      label: 'Ayarlar',
      icon: <Settings className="h-4 w-4" />,
      badge: updateCount > 0 ? updateCount : undefined,
    },
  ];

  return (
    <div className="min-h-screen bg-[#070b12] text-slate-100 flex flex-col">
      {/* Minimalist Üst Navigasyon */}
      <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#070b12]/90 backdrop-blur-md">
        <div className="mx-auto max-w-[1600px] px-3 sm:px-5 h-14 flex items-center justify-between gap-3">
          {/* Marka & Sekmeler */}
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-2">
              <div className="h-7 w-7 rounded-lg bg-gradient-to-br from-blue-500 to-cyan-400 flex items-center justify-center text-xs font-black text-slate-950">
                S
              </div>
              <div className="leading-tight">
                <div className="text-sm font-bold tracking-tight text-white">SMC Studio</div>
                <div className="text-[10px] text-slate-500 hidden sm:block">
                  Multi-Strategy Engine
                </div>
              </div>
            </div>

            <nav className="hidden lg:flex items-center gap-1">
              {navItems.map((item) => (
                <button
                  key={item.id}
                  onClick={() => navigateTab(item.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition ${
                    tab === item.id
                      ? 'bg-slate-800/90 text-white border border-slate-700/80'
                      : 'text-slate-400 hover:text-slate-100 hover:bg-slate-900'
                  }`}
                >
                  {item.icon}
                  <span>{item.label}</span>
                  {item.badge !== undefined && item.badge > 0 && (
                    <span className="font-num rounded-full bg-blue-500/20 px-1.5 py-0.5 text-[10px] text-blue-300">
                      {item.badge}
                    </span>
                  )}
                </button>
              ))}
            </nav>
          </div>

          {/* Sağ Durum Göstergeleri */}
          <div className="flex items-center gap-2">
            {summary && (
              <button
                onClick={() => navigateTab('autopilot')}
                className="flex items-center gap-2 rounded-lg border border-slate-800 bg-[#0d1320] px-2.5 py-1 text-xs hover:border-slate-700"
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    summary.autopilot_enabled ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'
                  }`}
                />
                <span className="font-num font-semibold text-white">
                  ${summary.equity.toLocaleString('en-US', { maximumFractionDigits: 0 })}
                </span>
              </button>
            )}

            <button
              type="button"
              onClick={handleCopyCurrentRoute}
              className="rounded-lg border border-slate-800 bg-[#0d1320] p-1.5 text-slate-400 hover:border-blue-500 hover:text-white"
              title="Mevcut sayfanın / işlemin özel paylaşım bağlantısını kopyala"
            >
              {copiedHeaderLink ? (
                <Check className="h-3.5 w-3.5 text-emerald-400" />
              ) : (
                <Link2 className="h-3.5 w-3.5" />
              )}
            </button>

            <div
              className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-[#0d1320] px-2 py-1 text-[11px] text-slate-300"
              title="Grafik ve tablo saat dilimi (TradingView ile eşitlemek için TR UTC+3 seçili olmalıdır)"
            >
              <Clock className="h-3 w-3 text-slate-400" />
              <select
                value={timezone}
                onChange={(e) => handleTimezoneChange(e.target.value as ChartTimezoneId)}
                className="bg-transparent text-[11px] font-medium text-slate-200 focus:outline-none cursor-pointer"
              >
                {TIMEZONE_OPTIONS.map((opt) => (
                  <option key={opt.id} value={opt.id} className="bg-[#0d1320] text-slate-100">
                    {opt.shortLabel}
                  </option>
                ))}
              </select>
            </div>

            <button
              onClick={async () => {
                await api.reloadStrategies();
                await loadStrategies();
              }}
              className="rounded-lg border border-slate-800 p-1.5 text-slate-400 hover:text-white"
              title="Yeni strateji dosyalarını yeniden tara"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>

            <div
              className={`inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] ${
                wsConnected
                  ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400'
                  : 'border-rose-500/30 bg-rose-500/10 text-rose-400'
              }`}
              title={wsConnected ? 'Canlı WebSocket bağlı' : 'WebSocket bağlanıyor'}
            >
              {wsConnected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
              <span className="hidden sm:inline">{wsConnected ? 'Canlı' : 'Bağlanıyor'}</span>
            </div>
          </div>
        </div>
      </header>

      {/* Ana İçerik */}
      <main className="flex-1 mx-auto w-full max-w-[1600px] px-3 sm:px-5 py-4 pb-20 lg:pb-6">
        <Suspense
          fallback={
            <div className="flex items-center justify-center py-24 text-sm text-slate-400">
              Sayfa yükleniyor...
            </div>
          }
        >
        {tab === 'live' && (
          <LiveCockpit
            symbol={symbol}
            timeframe={timeframe}
            strategyId={strategyId}
            timezone={timezone}
            watchlist={watchlist}
            strategies={usableStrategies}
            liveTicks={liveTicks}
            onSelectSymbol={handleSelectSymbol}
            onSelectTimeframe={handleSelectTimeframe}
            onSelectStrategy={handleSelectStrategy}
            onWatchlistChanged={loadWatchlist}
            onStrategiesChanged={loadStrategies}
          />
        )}

        {tab === 'signals' && (
          <SignalsPage
            selectedKind={route.signalKind}
            selectedRef={route.signalRef}
            overrideStrategyId={route.tab === 'signals' ? route.strategyId : undefined}
            overrideTimeframe={route.tab === 'signals' ? route.timeframe : undefined}
            timezone={timezone}
            strategies={usableStrategies}
            liveTicks={liveTicks}
            onSelectRecord={openSignalRecord}
            onOpenInLive={openInLive}
            onSummaryDirty={loadSummary}
          />
        )}

        {tab === 'scanner' && (
          <MultiScanner
            snapshot={scannerSnap}
            strategies={usableStrategies}
            watchlist={watchlist}
            liveTicks={liveTicks}
            onSnapshotUpdate={setScannerSnap}
            onWatchlistChanged={loadWatchlist}
            onOpenLive={openInLive}
          />
        )}

        {tab === 'strategies' && (
          <StrategiesPage
            strategies={strategies}
            globalSettings={globalSettings}
            initialSubTab={strategiesSubTab}
            initialSelectedStrategyId={route.selectedCatalogStrategyId}
            initialSelectedNoteId={route.selectedNoteId}
            onRouteChange={(sub, selId) => {
              setStrategiesSubTab(sub);
              const url = buildStrategiesUrl(sub, selId);
              pushUrl(url);
              setRoute({
                tab: 'strategies',
                strategiesSubTab: sub,
                selectedCatalogStrategyId: sub === 'catalog' ? selId : route.selectedCatalogStrategyId,
                selectedNoteId: sub === 'notes' ? selId : route.selectedNoteId,
              });
            }}
            onRefreshAll={async () => {
              await Promise.all([loadStrategies(), loadSummary()]);
            }}
            onGlobalUpdated={(settings, nextSummary) => {
              setGlobalSettings(settings);
              if (nextSummary) setSummary(nextSummary);
            }}
          />
        )}

        {tab === 'autopilot' && (
          <AutopilotDesk
            summary={summary}
            timezone={timezone}
            initialBottomTab={autopilotSubTab}
            onBottomTabChange={(sub) => {
              setAutopilotSubTab(sub);
              const url = buildAutopilotUrl(sub);
              pushUrl(url);
              setRoute({ tab: 'autopilot', autopilotSubTab: sub });
            }}
            onSummaryUpdate={setSummary}
            onInspectSignalRecord={(kind, ref) => openSignalRecord(kind, ref)}
            onOpenStrategySettings={() => openStrategiesTab('global')}
          />
        )}

        {tab === 'backtest' && (
          <BacktestStudio
            watchlist={watchlist}
            strategies={usableStrategies}
            globalSettings={globalSettings}
            timezone={timezone}
            deepRunId={route.tab === 'backtest' ? route.btRunId : undefined}
            deepStrategyId={route.tab === 'backtest' ? route.btStrategyId : undefined}
            deepTradeId={route.tab === 'backtest' ? route.btTradeId : undefined}
            deepTradeUid={route.tab === 'backtest' ? route.btTradeUid : undefined}
            deepSymbol={route.tab === 'backtest' ? route.btSymbol : undefined}
            deepTag={route.tab === 'backtest' ? route.btTag : undefined}
            deepOpenDossier={route.tab === 'backtest' ? route.btOpenDossier : undefined}
            onRouteSync={(url, replace = false) => {
              pushUrl(url, replace);
              const [p, q] = url.split('?');
              setRoute(parseLocationRoute(p, q ? `?${q}` : ''));
            }}
            onStrategiesUpdated={loadStrategies}
          />
        )}

        {tab === 'settings' && (
          <SettingsPage
            onUpdateDetected={setUpdateCount}
            onSettingsImported={async () => {
              await Promise.all([loadWatchlist(), loadStrategies(), loadSummary()]);
            }}
          />
        )}
        </Suspense>
      </main>

      {/* Mobil / Tablet Alt Navigasyon */}
      <nav className="lg:hidden fixed bottom-0 inset-x-0 z-30 border-t border-slate-800 bg-[#070b12]/95 backdrop-blur-md grid grid-cols-7">
        {navItems.map((item) => (
          <button
            key={item.id}
            onClick={() => navigateTab(item.id)}
            className={`flex flex-col items-center justify-center gap-0.5 py-2 text-[10px] truncate px-0.5 ${
              tab === item.id ? 'text-blue-400 font-semibold' : 'text-slate-500'
            }`}
          >
            {item.icon}
            <span className="truncate max-w-full">{item.label}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}

export default App;
