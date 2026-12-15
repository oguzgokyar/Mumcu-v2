import React from 'react';
import { Save } from 'lucide-react';
import { EquityChart } from '../../components/EquityChart';
import type {
  BacktestRunResult,
  BacktestStrategyResult,
  BacktestYearlyRow,
} from '../../types';
import type { ChartTimezoneId } from '../../utils/timezone';

interface Props {
  result: BacktestRunResult;
  selectedRes: BacktestStrategyResult | null | undefined;
  activeResultStrat: string;
  isMultiResult: boolean;
  activeSymbolFilter: string;
  displayedComparison: BacktestRunResult['comparison'];
  displayedEquityResults: BacktestStrategyResult[];
  displayedYearly: BacktestYearlyRow[];
  savingDefaults: boolean;
  timezone: ChartTimezoneId;
  onSelectSymbolFilter: (sym: string) => void;
  onSelectStrategyRow: (found: BacktestStrategyResult | undefined) => void;
  onSaveStrategyDefaults: (
    stratId: string,
    params: Record<string, unknown>,
    timeframe?: string
  ) => void;
}

export const BacktestSummaryTables: React.FC<Props> = ({
  result,
  selectedRes,
  activeResultStrat,
  isMultiResult,
  activeSymbolFilter,
  displayedComparison,
  displayedEquityResults,
  displayedYearly,
  savingDefaults,
  timezone,
  onSelectSymbolFilter,
  onSelectStrategyRow,
  onSaveStrategyDefaults,
}) => {
  return (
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
              onClick={() => onSelectSymbolFilter('ALL')}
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
                onClick={() => onSelectSymbolFilter(sym)}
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
                  onSelectStrategyRow(found);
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
                  <div className="text-[10px] text-slate-500">-${(row.total_fees ?? 0).toFixed(0)} fee</div>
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
                onSaveStrategyDefaults(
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
                    onClick={() => onSelectSymbolFilter(isSelSym ? 'ALL' : sb.symbol)}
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
    </>
  );
};
