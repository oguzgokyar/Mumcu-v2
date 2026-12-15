import React from 'react';
import { Activity } from 'lucide-react';
import type { SignalInspectKind, SignalItem, TradeItem } from '../../types';
import { formatDateTimeInTz, type ChartTimezoneId } from '../../utils/timezone';

interface Props {
  listTab: 'trades' | 'signals';
  onChangeListTab: (tab: 'trades' | 'signals') => void;
  activeSymbol?: string;
  symbolFilter: 'ALL' | 'CURRENT';
  onToggleSymbolFilter: () => void;
  filteredTrades: TradeItem[];
  filteredSignals: SignalItem[];
  selectedTradeId?: number | null;
  selectedSignalUid?: string | null;
  resolvedKind?: string;
  timezone: ChartTimezoneId;
  onSelectRecord: (kind: SignalInspectKind, ref: string) => void;
}

export const SignalsFeedSidebar: React.FC<Props> = ({
  listTab,
  onChangeListTab,
  activeSymbol,
  symbolFilter,
  onToggleSymbolFilter,
  filteredTrades,
  filteredSignals,
  selectedTradeId,
  selectedSignalUid,
  resolvedKind,
  timezone,
  onSelectRecord,
}) => {
  return (
    <div className="lg:col-span-4 xl:col-span-3 flex flex-col gap-3">
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="inline-flex rounded-lg border border-slate-800 bg-[#070b12] p-0.5">
            <button
              type="button"
              onClick={() => onChangeListTab('trades')}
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
              onClick={() => onChangeListTab('signals')}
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
              onClick={onToggleSymbolFilter}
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
                const isSelected = Boolean(selectedTradeId && selectedTradeId === item.id);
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
                resolvedKind === 'signal' && selectedSignalUid === s.signal_uid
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
  );
};
