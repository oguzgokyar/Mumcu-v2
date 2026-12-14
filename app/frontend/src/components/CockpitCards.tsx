/**
 * Canlı Takip Kokpiti & Sinyaller Sayfası Ortak Sağ Panel Bileşenleri (Single Source of Truth).
 *
 * - StrategyDecisionSummaryBlock: Seçili stratejinin skoru, gerekçesi, SL/TP seviyeleri ve
 *   adım adım Karar Kontrol Listesi (checklist).
 * - AllStrategiesDecisionsCard: Semboldeki diğer tüm stratejilerin (canlıda anlık, Sinyaller'de
 *   emrin açıldığı andaki) durumlarını listeler; tıklandığında sol grafiği o stratejiye geçirir.
 */

import React from 'react';
import { CheckCircle2, CircleDashed } from 'lucide-react';
import type { StrategyDecisionView } from '../types';

export function getDecisionSetupBadgeClass(setup?: string): string {
  if (setup === 'BUY') return 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30';
  if (setup === 'SELL') return 'bg-rose-500/15 text-rose-400 border-rose-500/30';
  return 'bg-slate-800/80 text-slate-300 border-slate-700';
}

interface DecisionSummaryProps {
  decision: StrategyDecisionView;
  digits: number;
  showLevels?: boolean;
  readySuffix?: string;
}

export const StrategyDecisionSummaryBlock: React.FC<DecisionSummaryProps> = ({
  decision,
  digits,
  showLevels = true,
  readySuffix = 'HAZIR',
}) => {
  const setupBadge = getDecisionSetupBadgeClass(decision.setup);

  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <span className={`rounded-md border px-2 py-0.5 text-xs font-semibold ${setupBadge}`}>
          {decision.setup === 'NONE' ? decision.stage_code : `${decision.setup} ${readySuffix}`}
        </span>
        <span className="font-num text-sm font-bold text-slate-100">
          {decision.score} <span className="text-[11px] font-normal text-slate-500">/ 100</span>
        </span>
      </div>

      {/* Skor Barı */}
      <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
        <div
          className={`h-full rounded-full transition-all ${
            decision.score >= 70
              ? 'bg-emerald-500'
              : decision.score >= 40
                ? 'bg-amber-500'
                : 'bg-slate-600'
          }`}
          style={{ width: `${Math.min(100, decision.score)}%` }}
        />
      </div>

      <p className="text-xs text-slate-300 leading-relaxed">{decision.reason}</p>

      {/* SL / TP Seviyeleri */}
      {showLevels && (decision.stop_loss || decision.take_profit_1) && (
        <div className="grid grid-cols-2 gap-1.5 pt-1">
          <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
            <div className="text-[10px] text-slate-500">Yapısal SL</div>
            <div className="font-num text-xs text-rose-400">
              {decision.stop_loss?.toFixed(digits) ?? '—'}
            </div>
          </div>
          <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-1.5">
            <div className="text-[10px] text-slate-500">Hedef TP1</div>
            <div className="font-num text-xs text-emerald-400">
              {decision.take_profit_1?.toFixed(digits) ?? '—'}
            </div>
          </div>
        </div>
      )}

      {/* Şart Kontrol Listesi */}
      {decision.checklist && decision.checklist.length > 0 && (
        <div className="pt-1 space-y-1.5">
          <div className="text-[11px] font-medium text-slate-400">Karar Kontrol Listesi</div>
          {decision.checklist.map((c, idx) => (
            <div
              key={idx}
              className="flex items-start gap-2 rounded-lg border border-slate-800/60 bg-[#090e18] px-2.5 py-1.5"
            >
              {c.ok ? (
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0 mt-0.5" />
              ) : (
                <CircleDashed className="h-3.5 w-3.5 text-slate-500 shrink-0 mt-0.5" />
              )}
              <div className="min-w-0">
                <div className="text-[11px] font-medium text-slate-200">{c.step}</div>
                <div className="text-[10px] text-slate-400 break-words">{c.detail}</div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

interface AllStrategiesProps {
  title: string;
  subtitle?: string;
  decisions: StrategyDecisionView[];
  selectedStrategyId: string;
  ownStrategyId?: string | null;
  onSelectStrategy: (strategyId: string) => void;
}

export const AllStrategiesDecisionsCard: React.FC<AllStrategiesProps> = ({
  title,
  subtitle,
  decisions,
  selectedStrategyId,
  ownStrategyId,
  onSelectStrategy,
}) => {
  return (
    <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
      <div className="mb-2">
        <div className="text-xs font-semibold text-slate-200">{title}</div>
        {subtitle && <div className="text-[10px] text-slate-500 mt-0.5">{subtitle}</div>}
      </div>
      <div className="space-y-1.5">
        {decisions.map((d) => {
          const isSelected = d.strategy_id === selectedStrategyId;
          const isOwn = Boolean(ownStrategyId && d.strategy_id === ownStrategyId);
          return (
            <button
              key={d.strategy_id}
              type="button"
              onClick={() => onSelectStrategy(d.strategy_id)}
              className={`w-full flex items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition ${
                isSelected
                  ? 'border-blue-500/50 bg-blue-500/10'
                  : 'border-slate-800/70 bg-[#090e18] hover:border-slate-700'
              }`}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-medium text-slate-200 truncate">
                    {d.strategy_name}
                  </span>
                  {isOwn && (
                    <span className="shrink-0 rounded bg-amber-500/15 border border-amber-500/30 px-1.5 py-0.5 text-[9px] font-semibold text-amber-300">
                      ★ Emir
                    </span>
                  )}
                </div>
                <div className="text-[10px] text-slate-500 truncate">
                  {d.reason ? `${d.stage_code} · ${d.reason}` : d.stage_code}
                </div>
              </div>
              <span
                className={`shrink-0 font-num text-xs font-semibold px-2 py-0.5 rounded ${
                  d.setup === 'BUY'
                    ? 'bg-emerald-500/15 text-emerald-400'
                    : d.setup === 'SELL'
                      ? 'bg-rose-500/15 text-rose-400'
                      : 'bg-slate-800 text-slate-400'
                }`}
              >
                {d.setup === 'NONE' ? d.score : `${d.setup} ${d.score}`}
              </span>
            </button>
          );
        })}
        {decisions.length === 0 && (
          <div className="text-[11px] text-slate-500 py-2 text-center">
            Strateji değerlendirmesi bulunamadı.
          </div>
        )}
      </div>
    </div>
  );
};
