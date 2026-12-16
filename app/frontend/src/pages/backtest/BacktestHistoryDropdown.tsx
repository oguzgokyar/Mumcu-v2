import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, History, RefreshCw, Search } from 'lucide-react';
import { formatDateTimeInTz, type ChartTimezoneId } from '../../utils/timezone';

export interface BacktestHistoryItem {
  id: string;
  created_at: string;
  symbol: string;
  timeframe: string;
  source: string;
  strategies: string[];
  summary?: {
    coverage_years?: number;
    timeframes_used?: string[];
    symbols?: string[];
    comparison?: Array<{
      strategy_id: string;
      strategy_name: string;
      net_pnl: number;
      net_return_pct: number;
      total_trades: number;
      win_rate_pct: number;
    }>;
  };
}

interface Props {
  history: BacktestHistoryItem[];
  activeRunId?: string | null;
  timezone: ChartTimezoneId;
  loadingRunId: string | null;
  refreshing?: boolean;
  onSelectRun: (runId: string) => Promise<void>;
  onRefreshHistory: () => Promise<void>;
}

export const BacktestHistoryDropdown: React.FC<Props> = ({
  history,
  activeRunId,
  timezone,
  loadingRunId,
  refreshing = false,
  onSelectRun,
  onRefreshHistory,
}) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const activeItem = useMemo(
    () => history.find((h) => h.id === activeRunId) || null,
    [history, activeRunId]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return history;
    return history.filter((h) => {
      const hay = `${h.id} ${h.symbol} ${h.timeframe} ${h.source} ${h.strategies.join(' ')}`.toLowerCase();
      return hay.includes(q);
    });
  }, [history, query]);

  return (
    <div ref={rootRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className={`inline-flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
          open
            ? 'border-blue-500/70 bg-blue-600/15 text-white'
            : 'border-slate-700/80 bg-[#090e18] text-slate-200 hover:border-blue-500/60 hover:text-white'
        }`}
        title="Kayıtlı geçmiş backtest koşularından hızlıca yükle"
      >
        <History className={`h-3.5 w-3.5 text-cyan-400 ${loadingRunId ? 'animate-spin' : ''}`} />
        {activeItem ? (
          <span className="font-num truncate max-w-[210px]">
            {activeItem.symbol} · {activeItem.timeframe === 'auto' ? 'OTO' : activeItem.timeframe.toUpperCase()} ·{' '}
            <span className="text-slate-400">{activeItem.id}</span>
          </span>
        ) : (
          <span>Geçmiş Backtestler ({history.length})</span>
        )}
        <ChevronDown
          className={`h-3.5 w-3.5 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open && (
        <div className="absolute right-0 mt-1.5 z-40 w-[340px] sm:w-[390px] rounded-xl border border-slate-700/90 bg-[#0b111e] shadow-2xl shadow-black/70 overflow-hidden">
          <div className="flex items-center gap-2 border-b border-slate-800 px-3 py-2 bg-[#080d17]">
            <Search className="h-3.5 w-3.5 text-slate-500 shrink-0" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Parite, strateji veya BT-... ile filtrele"
              autoFocus
              className="flex-1 bg-transparent text-xs text-slate-200 placeholder:text-slate-500 focus:outline-none"
            />
            <button
              type="button"
              onClick={() => void onRefreshHistory()}
              disabled={refreshing}
              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white disabled:opacity-40"
              title="Geçmiş listesini yenile"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            </button>
          </div>

          <div className="max-h-80 overflow-y-auto divide-y divide-slate-800/60">
            {filtered.length === 0 ? (
              <div className="px-4 py-6 text-center text-xs text-slate-500">
                {history.length === 0
                  ? 'Henüz kayıtlı backtest koşusu yok.'
                  : 'Aramayla eşleşen geçmiş koşu bulunamadı.'}
              </div>
            ) : (
              filtered.map((h) => {
                const isActive = h.id === activeRunId;
                const isLoading = loadingRunId === h.id;
                const comp = h.summary?.comparison || [];
                const best =
                  comp.length > 0
                    ? comp.reduce((a, b) => (b.net_return_pct > a.net_return_pct ? b : a), comp[0])
                    : null;
                return (
                  <button
                    key={h.id}
                    type="button"
                    disabled={Boolean(loadingRunId)}
                    onClick={async () => {
                      await onSelectRun(h.id);
                      setOpen(false);
                    }}
                    className={`w-full px-3 py-2.5 text-left transition flex items-start justify-between gap-2 ${
                      isActive ? 'bg-blue-500/15' : 'hover:bg-slate-800/45'
                    } disabled:opacity-60`}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        {isActive && <Check className="h-3 w-3 text-blue-400 shrink-0" />}
                        <span className="text-xs font-semibold text-white">{h.symbol}</span>
                        <span className="font-num rounded bg-cyan-500/10 border border-cyan-500/30 px-1.5 py-0.2 text-[10px] text-cyan-300">
                          {h.timeframe === 'auto' ? 'OTO TF' : h.timeframe.toUpperCase()}
                        </span>
                        <span className="font-num text-[10px] text-slate-500">{h.id}</span>
                      </div>
                      <div className="text-[10px] text-slate-400 mt-0.5 truncate">
                        {h.strategies.length} strateji · {h.source} · {formatDateTimeInTz(h.created_at, timezone)}
                      </div>
                    </div>

                    <div className="text-right shrink-0 font-num">
                      {isLoading ? (
                        <span className="text-[10px] text-blue-300">Yükleniyor...</span>
                      ) : best ? (
                        <>
                          <div
                            className={`text-[11px] font-semibold ${
                              best.net_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'
                            }`}
                          >
                            {best.net_return_pct >= 0 ? '+' : ''}
                            {best.net_return_pct.toFixed(1)}%
                          </div>
                          <div className="text-[10px] text-slate-500">{best.total_trades} işl.</div>
                        </>
                      ) : null}
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
};
