import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BarChart3,
  Bot,
  Clock,
  Radar,
  RefreshCw,
  Settings,
  SlidersHorizontal,
  Wifi,
  WifiOff,
} from 'lucide-react';
import { AutopilotDesk } from './pages/AutopilotDesk';
import { BacktestStudio } from './pages/BacktestStudio';
import { LiveCockpit } from './pages/LiveCockpit';
import { MultiScanner } from './pages/MultiScanner';
import { SettingsPage } from './pages/SettingsPage';
import { StrategiesPage } from './pages/StrategiesPage';
import { api } from './services/api';
import { liveWs } from './services/ws';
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
  StrategyMeta,
} from './types';

type TabId = 'live' | 'scanner' | 'strategies' | 'autopilot' | 'backtest' | 'settings';

export function App() {
  const [tab, setTab] = useState<TabId>('live');
  const [symbol, setSymbol] = useState('XAUUSD');
  const [timeframe, setTimeframe] = useState('15m');
  const [timezone, setTimezone] = useState<ChartTimezoneId>(() => loadSavedTimezone());

  const handleTimezoneChange = (next: ChartTimezoneId) => {
    setTimezone(next);
    saveTimezone(next);
  };
  const [strategyId, setStrategyId] = useState('bos_fvg_retest');

  const [wsConnected, setWsConnected] = useState(false);
  const [watchlist, setWatchlist] = useState<InstrumentItem[]>([]);
  const [strategies, setStrategies] = useState<StrategyMeta[]>([]);
  const [globalSettings, setGlobalSettings] = useState<GlobalSettings | null>(null);
  const [strategiesSubTab, setStrategiesSubTab] = useState<'catalog' | 'global'>('catalog');
  const [tfInitialized, setTfInitialized] = useState(false);
  const [summary, setSummary] = useState<OperationsSummary | null>(null);
  const [scannerSnap, setScannerSnap] = useState<ScannerSnapshot | null>(null);
  const [liveTicks, setLiveTicks] = useState<Record<string, LiveTick>>({});
  const [updateCount, setUpdateCount] = useState<number>(0);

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

  const handleSelectStrategy = useCallback(
    (sid: string) => {
      setStrategyId(sid);
      const found = strategies.find((s) => s.id === sid);
      const recTf = found?.default_timeframe || found?.recommended_timeframe;
      if (recTf) {
        setTimeframe(recTf);
      }
    },
    [strategies]
  );

  const openStrategiesTab = (sub: 'catalog' | 'global' = 'catalog') => {
    setStrategiesSubTab(sub);
    setTab('strategies');
  };

  const activeStrategies = strategies.filter((s) => s.enabled);
  const usableStrategies = activeStrategies.length > 0 ? activeStrategies : strategies;

  const openInLive = (sym: string, sid: string, tf?: string) => {
    setSymbol(sym);
    setStrategyId(sid);
    const found = strategies.find((s) => s.id === sid);
    setTimeframe(tf || found?.default_timeframe || found?.recommended_timeframe || timeframe);
    setTab('live');
  };

  const navItems: Array<{ id: TabId; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: 'live', label: 'Canlı Takip', icon: <Activity className="h-4 w-4" /> },
    {
      id: 'scanner',
      label: 'Çoklu Tarayıcı',
      icon: <Radar className="h-4 w-4" />,
      badge: scannerSnap?.signals_count || undefined,
    },
    {
      id: 'strategies',
      label: 'Stratejiler',
      icon: <SlidersHorizontal className="h-4 w-4" />,
      badge: activeStrategies.length || undefined,
    },
    {
      id: 'autopilot',
      label: 'Otopilot',
      icon: <Bot className="h-4 w-4" />,
      badge: summary?.open_positions_count || undefined,
    },
    { id: 'backtest', label: 'Backtest', icon: <BarChart3 className="h-4 w-4" /> },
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
          <div className="flex items-center gap-5">
            <div className="flex items-center gap-2">
              <div className="h-7 w-7 rounded-lg bg-gradient-to-br from-blue-500 to-cyan-400 flex items-center justify-center text-xs font-black text-slate-950">
                S
              </div>
              <div className="leading-tight">
                <div className="text-sm font-bold tracking-tight text-white">SMC Studio</div>
                <div className="text-[10px] text-slate-500 hidden sm:block">Multi-Strategy Engine</div>
              </div>
            </div>

            <nav className="hidden md:flex items-center gap-1">
              {navItems.map((item) => (
                <button
                  key={item.id}
                  onClick={() => setTab(item.id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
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
          <div className="flex items-center gap-2.5">
            {/* Canlı XAUUSD & EURUSD mini fiyatlar */}
            <div className="hidden xl:flex items-center gap-2">
              {(['XAUUSD', 'EURUSD'] as const).map((sym) => {
                const t = liveTicks[sym];
                if (!t) return null;
                return (
                  <button
                    key={sym}
                    onClick={() => openInLive(sym, strategyId, timeframe)}
                    className="rounded-lg border border-slate-800 bg-[#0d1320] px-2.5 py-1 text-[11px] font-num hover:border-slate-700"
                  >
                    <span className="text-slate-400 mr-1.5">{sym}</span>
                    <span className="text-slate-100 font-semibold">
                      {t.mid.toFixed(sym === 'EURUSD' ? 5 : 2)}
                    </span>
                  </button>
                );
              })}
            </div>

            {summary && (
              <button
                onClick={() => setTab('autopilot')}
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
      <main className="flex-1 mx-auto w-full max-w-[1600px] px-3 sm:px-5 py-4 pb-20 md:pb-6">
        {tab === 'live' && (
          <LiveCockpit
            symbol={symbol}
            timeframe={timeframe}
            strategyId={strategyId}
            timezone={timezone}
            watchlist={watchlist}
            strategies={usableStrategies}
            liveTicks={liveTicks}
            onSelectSymbol={setSymbol}
            onSelectTimeframe={setTimeframe}
            onSelectStrategy={handleSelectStrategy}
            onWatchlistChanged={loadWatchlist}
            onStrategiesChanged={loadStrategies}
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
            strategies={usableStrategies}
            onSummaryUpdate={setSummary}
            onOpenLive={openInLive}
            onOpenStrategySettings={() => openStrategiesTab('global')}
          />
        )}

        {tab === 'backtest' && (
          <BacktestStudio
            watchlist={watchlist}
            strategies={usableStrategies}
            globalSettings={globalSettings}
            timezone={timezone}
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
      </main>

      {/* Mobil Alt Navigasyon */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 z-30 border-t border-slate-800 bg-[#070b12]/95 backdrop-blur-md grid grid-cols-6">
        {navItems.map((item) => (
          <button
            key={item.id}
            onClick={() => setTab(item.id)}
            className={`flex flex-col items-center justify-center gap-0.5 py-2 text-[10px] ${
              tab === item.id ? 'text-blue-400 font-semibold' : 'text-slate-500'
            }`}
          >
            {item.icon}
            <span>{item.label}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}

export default App;
