import React, { useCallback, useEffect, useState } from 'react';
import {
  ArrowUpRight,
  Filter,
  Plus,
  Radar,
  RefreshCw,
  Trash2,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  InstrumentItem,
  LiveTick,
  ScannerSnapshot,
  StrategyMeta,
} from '../types';

const QUICK_ADD = ['GBPUSD', 'USDJPY', 'XAGUSD', 'NAS100', 'MSFT', 'TSLA', 'ASELS.IS'];
const TIMEFRAMES = ['auto', '5m', '15m', '1h', '4h', '1d'];

interface Props {
  snapshot: ScannerSnapshot | null;
  strategies: StrategyMeta[];
  watchlist: InstrumentItem[];
  liveTicks: Record<string, LiveTick>;
  onSnapshotUpdate: (snap: ScannerSnapshot) => void;
  onWatchlistChanged: () => void;
  onOpenLive: (symbol: string, strategyId: string, timeframe: string) => void;
}

export const MultiScanner: React.FC<Props> = ({
  snapshot,
  strategies,
  watchlist,
  liveTicks,
  onSnapshotUpdate,
  onWatchlistChanged,
  onOpenLive,
}) => {
  const [timeframe, setTimeframe] = useState(snapshot?.timeframe || 'auto');
  const [assetFilter, setAssetFilter] = useState<'all' | 'fx' | 'stock'>('all');
  const [onlySignals, setOnlySignals] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [newSym, setNewSym] = useState('');
  const [error, setError] = useState<string | null>(null);

  const runScan = useCallback(
    async (tf = timeframe) => {
      setScanning(true);
      setError(null);
      try {
        const snap = await api.scanNow({ timeframe: tf });
        onSnapshotUpdate(snap);
      } catch (err) {
        setError((err as Error).message);
      } finally {
        setScanning(false);
      }
    },
    [timeframe, onSnapshotUpdate]
  );

  useEffect(() => {
    if (!snapshot || snapshot.rows.length === 0) {
      runScan(timeframe);
    }
  }, []);

  const handleAddSymbol = async (sym: string) => {
    const cleaned = sym.trim().toUpperCase();
    if (!cleaned) return;
    try {
      await api.addWatchlist(cleaned);
      setNewSym('');
      onWatchlistChanged();
      await runScan(timeframe);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleRemoveSymbol = async (sym: string) => {
    try {
      await api.removeWatchlist(sym);
      onWatchlistChanged();
      await runScan(timeframe);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const rows = (snapshot?.rows || []).filter((r) => {
    if (assetFilter === 'stock' && r.asset_class !== 'stock') return false;
    if (assetFilter === 'fx' && r.asset_class === 'stock') return false;
    if (onlySignals && !r.has_signal) return false;
    return true;
  });

  const stratCols = snapshot?.strategies?.length
    ? snapshot.strategies
    : strategies.map((s) => ({
        id: s.id,
        name: s.name,
        category: s.category,
        timeframe: s.default_timeframe || s.recommended_timeframe,
      }));

  const resolveCellTimeframe = (stratId: string, cellTf?: string, colTf?: string): string => {
    if (cellTf && cellTf !== 'auto') return cellTf;
    if (colTf && colTf !== 'auto') return colTf;
    if (timeframe !== 'auto') return timeframe;
    const meta = strategies.find((s) => s.id === stratId);
    return meta?.default_timeframe || meta?.recommended_timeframe || '15m';
  };

  const existingSet = new Set(watchlist.map((w) => w.symbol));

  return (
    <div className="flex flex-col gap-4">
      {/* Üst Kontrol Çubuğu */}
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="rounded-lg bg-blue-500/15 p-2 text-blue-400">
              <Radar className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-white">Çoklu Varlık × Çoklu Strateji Canlı Tarayıcı</h2>
              <p className="text-xs text-slate-400">
                Pariteler ve hisseleri tüm aktif SMC stratejilerinde eşzamanlı tarayın; herhangi bir hücreye tıklayıp canlı grafiğe geçin.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center rounded-lg border border-slate-800 bg-[#070b12] p-0.5">
              {TIMEFRAMES.map((tf) => (
                <button
                  key={tf}
                  onClick={() => {
                    setTimeframe(tf);
                    runScan(tf);
                  }}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    timeframe === tf ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
                  }`}
                  title={tf === 'auto' ? 'Her strateji kendi varsayılan zaman diliminde taranır' : undefined}
                >
                  {tf === 'auto' ? 'OTO (Strateji)' : tf.toUpperCase()}
                </button>
              ))}
            </div>

            <button
              onClick={() => runScan(timeframe)}
              disabled={scanning}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-500 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${scanning ? 'animate-spin' : ''}`} />
              {scanning ? 'Taranıyor...' : 'Şimdi Tara'}
            </button>
          </div>
        </div>

        {/* Filtreler & Hızlı Sembol/Hisse Ekleme */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/70">
          <div className="flex flex-wrap items-center gap-2">
            <Filter className="h-3.5 w-3.5 text-slate-500" />
            {(
              [
                ['all', 'Tümü'],
                ['fx', 'Parite & Emtia'],
                ['stock', 'Hisseler'],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => setAssetFilter(k)}
                className={`rounded-md border px-2.5 py-1 text-xs transition ${
                  assetFilter === k
                    ? 'border-blue-500/50 bg-blue-500/15 text-blue-300'
                    : 'border-slate-800 text-slate-400 hover:text-slate-200'
                }`}
              >
                {lbl}
              </button>
            ))}

            <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 ml-2 cursor-pointer">
              <input
                type="checkbox"
                checked={onlySignals}
                onChange={(e) => setOnlySignals(e.target.checked)}
                className="accent-emerald-500"
              />
              Sadece Hazır Sinyaller
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleAddSymbol(newSym);
              }}
              className="inline-flex items-center gap-1"
            >
              <input
                value={newSym}
                onChange={(e) => setNewSym(e.target.value)}
                placeholder="Sembol ekle (örn. GARAN.IS)"
                className="w-44 rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1 text-xs text-slate-200 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none"
              />
              <button
                type="submit"
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1 text-xs text-slate-200 hover:bg-slate-700"
              >
                <Plus className="h-3.5 w-3.5" />
                Ekle
              </button>
            </form>

            {QUICK_ADD.filter((s) => !existingSet.has(s))
              .slice(0, 4)
              .map((s) => (
                <button
                  key={s}
                  onClick={() => handleAddSymbol(s)}
                  className="rounded-md border border-slate-800 bg-[#090e18] px-2 py-1 text-[11px] text-slate-400 hover:border-blue-500/50 hover:text-white"
                >
                  + {s}
                </button>
              ))}
          </div>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Canlı Matris Tablosu */}
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
              <th className="py-3 px-4">Enstrüman</th>
              <th className="py-3 px-3 text-right">Canlı Fiyat</th>
              <th className="py-3 px-3 text-right">Değişim</th>
              {stratCols.map((sc) => {
                const colTf = resolveCellTimeframe(sc.id, undefined, sc.timeframe);
                return (
                  <th
                    key={sc.id}
                    style={{ maxWidth: 260 }}
                    className="py-3 px-3 text-center min-w-[165px] max-w-[260px]"
                  >
                    <div className="inline-flex max-w-full items-center justify-center gap-1.5 text-slate-200 normal-case font-semibold text-xs">
                      <span className="truncate">{sc.name}</span>
                      <span className="shrink-0 font-num rounded bg-cyan-500/10 border border-cyan-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
                        {colTf.toUpperCase()}
                      </span>
                    </div>
                    <div className="text-[10px] text-slate-500 font-normal truncate">{sc.category}</div>
                  </th>
                );
              })}
              <th className="py-3 px-3 text-right">İşlem</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 text-xs">
            {rows.map((r) => {
              const t = liveTicks[r.symbol];
              const price = t?.mid ?? r.price;
              return (
                <tr key={r.symbol} className="hover:bg-slate-800/25 transition">
                  <td className="py-3 px-4">
                    <div className="font-semibold text-white">{r.symbol}</div>
                    <div className="text-[11px] text-slate-500">{r.name}</div>
                  </td>

                  <td className="py-3 px-3 text-right font-num">
                    <div className="text-slate-100 font-medium">
                      {price != null ? price.toFixed(r.digits) : '—'}
                    </div>
                    <div className="text-[10px] text-slate-500">
                      {r.spread_pips > 0 ? `${r.spread_pips.toFixed(1)} pip` : r.price_source}
                    </div>
                  </td>

                  <td className="py-3 px-3 text-right font-num">
                    <span className={r.change_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                      {r.change_pct >= 0 ? '+' : ''}
                      {r.change_pct.toFixed(2)}%
                    </span>
                  </td>

                  {stratCols.map((sc) => {
                    const cell = r.cells[sc.id];
                    if (!cell) {
                      return (
                        <td
                          key={sc.id}
                          style={{ maxWidth: 260 }}
                          className="py-3 px-3 text-center text-slate-600 max-w-[260px]"
                        >
                          —
                        </td>
                      );
                    }
                    const isBuy = cell.setup === 'BUY';
                    const isSell = cell.setup === 'SELL';
                    const isWait = cell.stage_code === 'WAIT_ZONE' || cell.stage_code === 'R_BAND';
                    const cls = isBuy
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                      : isSell
                        ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                        : isWait
                          ? 'border-amber-500/30 bg-amber-500/10 text-amber-300'
                          : 'border-slate-800 bg-[#090e18] text-slate-400';

                    return (
                      <td
                        key={sc.id}
                        style={{ maxWidth: 260 }}
                        className="py-2.5 px-2.5 text-center max-w-[260px]"
                      >
                        <button
                          onClick={() =>
                            onOpenLive(r.symbol, sc.id, resolveCellTimeframe(sc.id, cell.timeframe, sc.timeframe))
                          }
                          title={cell.reason}
                          className={`w-full max-w-[240px] mx-auto block overflow-hidden rounded-lg border px-2.5 py-1.5 transition hover:brightness-125 ${cls}`}
                        >
                          <div className="flex items-center justify-between gap-1 font-num text-xs font-semibold">
                            <span>{isBuy || isSell ? cell.setup : cell.stage_code}</span>
                            <span>{cell.score}</span>
                          </div>
                          <div className="text-[10px] opacity-80 truncate text-left mt-0.5">
                            {cell.reason}
                          </div>
                        </button>
                      </td>
                    );
                  })}

                  <td className="py-3 px-3 text-right">
                    <div className="inline-flex items-center gap-1">
                      <button
                        onClick={() => {
                          const firstCol = stratCols[0];
                          const sid = firstCol?.id || 'bos_fvg_retest';
                          onOpenLive(r.symbol, sid, resolveCellTimeframe(sid, r.cells[sid]?.timeframe, firstCol?.timeframe));
                        }}
                        className="rounded-md border border-slate-800 p-1.5 text-slate-300 hover:border-blue-500 hover:text-white"
                        title="Canlı grafiği aç"
                      >
                        <ArrowUpRight className="h-3.5 w-3.5" />
                      </button>
                      <button
                        onClick={() => handleRemoveSymbol(r.symbol)}
                        className="rounded-md border border-slate-800 p-1.5 text-slate-500 hover:border-rose-500/60 hover:text-rose-400"
                        title="Listeden çıkar"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })}

            {rows.length === 0 && (
              <tr>
                <td colSpan={stratCols.length + 4} className="py-10 text-center text-slate-500">
                  {scanning ? 'Enstrümanlar taranıyor...' : 'Gösterilecek enstrüman bulunamadı.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
