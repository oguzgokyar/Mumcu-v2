import React, { useState } from 'react';
import { Check, Copy, Sparkles, X } from 'lucide-react';
import type { AiDossierAnalysisMode, AiDossierResponse } from '../types';

interface Props {
  dossierModal: AiDossierResponse | null;
  onClose: () => void;
  onCopyPrompt?: (prompt: string) => Promise<void> | void;
}

function getModeBadgeStyle(mode?: AiDossierAnalysisMode): string {
  switch (mode) {
    case 'live_position':
    case 'active_signal':
      return 'border-cyan-500/40 bg-cyan-500/15 text-cyan-300';
    case 'closed_trade':
      return 'border-blue-500/40 bg-blue-500/15 text-blue-300';
    case 'historical_signal':
      return 'border-amber-500/40 bg-amber-500/15 text-amber-300';
    case 'backtest_trade':
    default:
      return 'border-purple-500/40 bg-purple-500/15 text-purple-300';
  }
}

export const AiDossierModal: React.FC<Props> = ({
  dossierModal,
  onClose,
  onCopyPrompt,
}) => {
  const [copied, setCopied] = useState(false);

  if (!dossierModal) return null;

  const { dossier, ai_prompt } = dossierModal;
  const mode = dossier.analysis_mode || dossierModal.analysis_mode || 'backtest_trade';
  const isSignalMode = mode === 'active_signal' || mode === 'historical_signal';
  const isLivePosition = mode === 'live_position';
  const badgeText =
    dossier.lifecycle_badge ||
    (mode === 'live_position'
      ? 'ETKİN İŞLEM'
      : mode === 'closed_trade'
        ? 'GEÇMİŞ İŞLEM'
        : mode === 'active_signal'
          ? 'ETKİN SİNYAL'
          : mode === 'historical_signal'
            ? 'GEÇMİŞ SİNYAL'
            : 'BACKTEST');

  const tr = dossier.trade;
  const pnlVal = isLivePosition ? (tr.unrealized_pnl ?? tr.pnl ?? 0) : (tr.pnl ?? 0);
  const rVal = tr.r_multiple ?? 0;

  const handleCopy = async () => {
    try {
      if (onCopyPrompt) {
        await onCopyPrompt(ai_prompt);
      } else {
        await navigator.clipboard.writeText(ai_prompt);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-3xl max-h-[86vh] flex flex-col rounded-xl border border-slate-700 bg-[#0d1320] overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-white">
              <Sparkles className="h-4 w-4 text-purple-400 shrink-0" />
              <span>AI Analiz Paketi</span>
              <span
                className={`rounded border px-1.5 py-0.5 text-[10px] font-bold tracking-wide ${getModeBadgeStyle(
                  mode
                )}`}
              >
                {badgeText}
              </span>
            </div>
            <div className="font-num text-[11px] text-cyan-300 mt-0.5 truncate">
              {dossier.trade_uid} · {dossier.symbol} · {dossier.timeframe.toUpperCase()} ·{' '}
              {dossier.sl_tp_policy}
              {dossier.session?.label ? ` · ${dossier.session.label}` : ''}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-purple-500 transition"
            >
              {copied ? (
                <Check className="h-3.5 w-3.5 text-emerald-300" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              {copied ? 'Kopyalandı' : 'Tüm Promptu Kopyala'}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-400 hover:text-white"
              title="Kapat"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="p-4 overflow-y-auto space-y-3">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-num">
            {isSignalMode ? (
              <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
                <div className="text-[10px] font-sans text-slate-500">Sinyal Durumu</div>
                <div className="font-bold text-purple-300">
                  {tr.status || dossier.lifecycle_status || 'SIGNAL'} · Skor{' '}
                  {tr.score ?? dossier.anatomy.decision_score ?? '-'}
                </div>
              </div>
            ) : (
              <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
                <div className="text-[10px] font-sans text-slate-500">
                  {isLivePosition ? 'Yüzen PnL / R' : 'Sonuç / R'}
                </div>
                <div
                  className={
                    pnlVal >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'
                  }
                >
                  {pnlVal >= 0 ? '+' : ''}${pnlVal.toFixed(2)} ({rVal >= 0 ? '+' : ''}
                  {rVal}R)
                </div>
              </div>
            )}

            <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
              <div className="text-[10px] font-sans text-slate-500">
                {isLivePosition
                  ? 'Anlık MFE / MAE'
                  : isSignalMode
                    ? 'Sinyal Sonrası MFE / MAE'
                    : 'MFE / MAE'}
              </div>
              <div>
                <span className="text-emerald-400">
                  {tr.mfe_r != null ? `+${tr.mfe_r}R` : '-'}
                </span>
                <span className="text-slate-600"> / </span>
                <span className="text-rose-400">{tr.mae_r != null ? `${tr.mae_r}R` : '-'}</span>
              </div>
            </div>

            <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
              <div className="text-[10px] font-sans text-slate-500">Planlanan R:R / Risk</div>
              <div className="text-slate-200">
                {tr.planned_rr ?? '-'}R ({tr.risk_pips ?? '-'}p)
              </div>
            </div>

            <div className="rounded-lg border border-slate-800 bg-[#090e18] p-2.5">
              <div className="text-[10px] font-sans text-slate-500">OHLCV Penceresi</div>
              <div className="text-cyan-300">{dossier.ohlcv_window.length} mum</div>
            </div>
          </div>

          <pre className="rounded-lg border border-slate-800 bg-[#070b12] p-3 text-[11px] font-num text-slate-300 whitespace-pre-wrap overflow-x-auto max-h-[50vh]">
            {ai_prompt}
          </pre>
        </div>
      </div>
    </div>
  );
};
