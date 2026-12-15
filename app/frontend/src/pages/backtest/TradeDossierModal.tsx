import React from 'react';
import { Copy, Sparkles, X } from 'lucide-react';
import type { TradeDossierResponse } from '../../types';

interface Props {
  dossierModal: TradeDossierResponse | null;
  onClose: () => void;
  onCopyPrompt: (prompt: string) => void;
}

export const TradeDossierModal: React.FC<Props> = ({
  dossierModal,
  onClose,
  onCopyPrompt,
}) => {
  if (!dossierModal) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
      onClick={onClose}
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
              onClick={() => onCopyPrompt(dossierModal.ai_prompt)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-purple-500"
            >
              <Copy className="h-3.5 w-3.5" />
              Tüm Promptu Kopyala
            </button>
            <button
              type="button"
              onClick={onClose}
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
              <div
                className={
                  dossierModal.dossier.trade.pnl >= 0
                    ? 'text-emerald-400 font-bold'
                    : 'text-rose-400 font-bold'
                }
              >
                {dossierModal.dossier.trade.pnl >= 0 ? '+' : ''}$
                {dossierModal.dossier.trade.pnl.toFixed(2)} ({dossierModal.dossier.trade.r_multiple}R)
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
  );
};
