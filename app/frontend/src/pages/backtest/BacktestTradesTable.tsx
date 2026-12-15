import React from 'react';
import { Copy, Link2, Plus, Sparkles, Tag, Trash2, X } from 'lucide-react';
import type { BacktestStrategyResult, BacktestTagDef, BacktestTrade } from '../../types';
import { formatDateTimeInTz, getTimezoneShortLabel, type ChartTimezoneId } from '../../utils/timezone';
import { QUICK_TAG_PRESETS, TAG_COLOR_STYLES } from './backtestHelpers';

interface Props {
  selectedRes: BacktestStrategyResult;
  isMultiResult: boolean;
  activeSymbolFilter: string;
  tradesList: BacktestTrade[];
  allStratTrades: BacktestTrade[];
  currentTr: BacktestTrade | null;
  loadingDossierUid: string | null;
  runTags: BacktestTagDef[];
  tagColorMap: Record<string, string>;
  activeTagTab: string;
  setActiveTagTab: (tab: string) => void;
  newTagOpen: boolean;
  setNewTagOpen: React.Dispatch<React.SetStateAction<boolean>>;
  newTagName: string;
  setNewTagName: (v: string) => void;
  newTagColor: string;
  setNewTagColor: (v: string) => void;
  timezone: ChartTimezoneId;
  handleCreateRunTag: (name: string, color: string) => Promise<void> | void;
  handleDeleteRunTag: (tagName: string) => Promise<void> | void;
  handleSelectTrade: (trade: BacktestTrade) => Promise<void> | void;
  handleCopyUid: (uid: string) => Promise<void> | void;
  handleShareTradeLink: (trade: BacktestTrade) => Promise<void> | void;
  handleCopyAiPrompt: (tradeUid: string, openPreview?: boolean) => Promise<void> | void;
}

export const BacktestTradesTable: React.FC<Props> = ({
  selectedRes,
  isMultiResult,
  activeSymbolFilter,
  tradesList,
  allStratTrades,
  currentTr,
  loadingDossierUid,
  runTags,
  tagColorMap,
  activeTagTab,
  setActiveTagTab,
  newTagOpen,
  setNewTagOpen,
  newTagName,
  setNewTagName,
  newTagColor,
  setNewTagColor,
  timezone,
  handleCreateRunTag,
  handleDeleteRunTag,
  handleSelectTrade,
  handleCopyUid,
  handleShareTradeLink,
  handleCopyAiPrompt,
}) => {
  const tabWins = tradesList.filter((t) => t.pnl > 0).length;
  const tabWr = tradesList.length > 0 ? (tabWins / tradesList.length) * 100 : 0;
  const tabNetPnl = tradesList.reduce((acc, t) => acc + t.pnl, 0);
  const tabAvgR =
    tradesList.length > 0
      ? tradesList.reduce((acc, t) => acc + (t.r_multiple || 0), 0) / tradesList.length
      : 0;

  return (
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
  );
};
