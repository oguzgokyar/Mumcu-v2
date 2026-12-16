import React, { useEffect, useState } from 'react';
import {
  BarChart3,
  CheckCircle2,
  ChevronDown,
  Database,
  Download,
  Play,
  RotateCcw,
  Shield,
  Sliders,
  Upload,
} from 'lucide-react';
import { DynamicParamsForm } from '../../components/DynamicParamsForm';
import type {
  HistoricalArchiveStatus,
  StrategyMeta,
  StrategyRiskConfig,
} from '../../types';
import {
  DEFAULT_RISK_CFG,
  DURATION_PRESETS,
  SINYALCI_FIVE,
} from './backtestHelpers';

type AccordionKey = 'market' | 'source' | 'risk' | 'strategies' | 'params';

const ACCORDION_STORAGE_KEY = 'smc_bt_accordion_v1';

const DEFAULT_OPEN: Record<AccordionKey, boolean> = {
  market: true,
  source: false,
  risk: false,
  strategies: true,
  params: false,
};

function loadAccordionState(): Record<AccordionKey, boolean> {
  try {
    const raw = window.localStorage.getItem(ACCORDION_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Record<AccordionKey, boolean>>;
      return { ...DEFAULT_OPEN, ...parsed };
    }
  } catch {
    // ignore
  }
  return { ...DEFAULT_OPEN };
}

interface AccordionSectionProps {
  id: AccordionKey;
  title: string;
  badge: React.ReactNode;
  icon?: React.ReactNode;
  open: boolean;
  onToggle: (id: AccordionKey) => void;
  children: React.ReactNode;
}

const AccordionSection: React.FC<AccordionSectionProps> = ({
  id,
  title,
  badge,
  icon,
  open,
  onToggle,
  children,
}) => (
  <div className="rounded-lg border border-slate-800/80 bg-[#090e18] overflow-hidden">
    <button
      type="button"
      onClick={() => onToggle(id)}
      aria-expanded={open}
      className="w-full flex items-center justify-between gap-2 px-3 py-2 text-left transition hover:bg-slate-800/35"
    >
      <span className="inline-flex items-center gap-1.5 min-w-0">
        {icon}
        <span className="text-[11px] font-semibold text-slate-200 truncate">{title}</span>
      </span>
      <span className="inline-flex items-center gap-1.5 shrink-0">
        <span className="font-num rounded border border-slate-700/70 bg-[#0d1320] px-1.5 py-0.5 text-[10px] text-slate-300 max-w-[135px] truncate">
          {badge}
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 text-slate-400 transition-transform duration-150 ${
            open ? 'rotate-180 text-blue-400' : ''
          }`}
        />
      </span>
    </button>
    {open && <div className="border-t border-slate-800/70 p-2.5 space-y-2.5">{children}</div>}
  </div>
);

interface Props {
  symbolOptions: string[];
  selectedSymbols: string[];
  setSelectedSymbols: React.Dispatch<React.SetStateAction<string[]>>;
  toggleSymbol: (sym: string) => void;
  primarySelectedSymbol: string;
  timeframeMode: 'strategy_default' | 'fixed';
  setTimeframeMode: (m: 'strategy_default' | 'fixed') => void;
  timeframe: string;
  setTimeframe: (tf: string) => void;
  source: 'archive' | 'auto' | 'biquote' | 'yahoo' | 'csv';
  setSource: (s: 'archive' | 'auto' | 'biquote' | 'yahoo' | 'csv') => void;
  candleAlign: 'ny_close' | 'utc';
  setCandleAlign: (a: 'ny_close' | 'utc') => void;
  years: number;
  setYears: (y: number) => void;
  csvFiles: Array<{ name: string; path: string }>;
  csvName: string;
  setCsvName: (n: string) => void;
  handleUploadCsv: (e: React.ChangeEvent<HTMLInputElement>) => void;
  limit: number;
  setLimit: (l: number) => void;
  archiveStatuses: Record<string, HistoricalArchiveStatus>;
  readySelectedCount: number;
  primaryArchiveStatus: HistoricalArchiveStatus | null;
  syncingArchive: boolean;
  handleSyncArchive: (force?: boolean) => void;
  initialBalance: number;
  setInitialBalance: (v: number) => void;
  riskPct: number;
  setRiskPct: (v: number) => void;
  tpR: number;
  setTpR: (v: number) => void;
  commissionBps: number;
  setCommissionBps: (v: number) => void;
  useDynamicSpread: boolean;
  setUseDynamicSpread: (v: boolean) => void;
  useNewsShield: boolean;
  setUseNewsShield: (v: boolean) => void;
  killzoneOnly: boolean;
  setKillzoneOnly: (v: boolean) => void;
  newsEventsCount: number;
  syncingNews: boolean;
  onSyncNews: () => Promise<void>;
  strategies: StrategyMeta[];
  selectedStrategies: string[];
  setSelectedStrategies: React.Dispatch<React.SetStateAction<string[]>>;
  toggleStrat: (sid: string) => void;
  activeStratMeta: StrategyMeta | undefined;
  activeParamTab: string;
  setActiveParamTab: (sid: string) => void;
  paramMap: Record<string, Record<string, unknown>>;
  setParamMap: React.Dispatch<React.SetStateAction<Record<string, Record<string, unknown>>>>;
  riskMap: Record<string, StrategyRiskConfig>;
  setRiskMap: React.Dispatch<React.SetStateAction<Record<string, StrategyRiskConfig>>>;
  isActiveStratDirty: boolean;
  anyStratDirtyCount: number;
  onRevertLocalDefaults: (meta: StrategyMeta) => void;
  running: boolean;
  onRun: () => void;
}

export const BacktestConfigSidebar: React.FC<Props> = ({
  symbolOptions,
  selectedSymbols,
  setSelectedSymbols,
  toggleSymbol,
  primarySelectedSymbol,
  timeframeMode,
  setTimeframeMode,
  timeframe,
  setTimeframe,
  source,
  setSource,
  candleAlign,
  setCandleAlign,
  years,
  setYears,
  csvFiles,
  csvName,
  setCsvName,
  handleUploadCsv,
  limit,
  setLimit,
  archiveStatuses,
  readySelectedCount,
  primaryArchiveStatus,
  syncingArchive,
  handleSyncArchive,
  initialBalance,
  setInitialBalance,
  riskPct,
  setRiskPct,
  tpR,
  setTpR,
  commissionBps,
  setCommissionBps,
  useDynamicSpread,
  setUseDynamicSpread,
  useNewsShield,
  setUseNewsShield,
  killzoneOnly,
  setKillzoneOnly,
  newsEventsCount,
  syncingNews,
  onSyncNews,
  strategies,
  selectedStrategies,
  setSelectedStrategies,
  toggleStrat,
  activeStratMeta,
  activeParamTab,
  setActiveParamTab,
  paramMap,
  setParamMap,
  riskMap,
  setRiskMap,
  isActiveStratDirty,
  anyStratDirtyCount,
  onRevertLocalDefaults,
  running,
  onRun,
}) => {
  const [openSections, setOpenSections] = useState<Record<AccordionKey, boolean>>(loadAccordionState);

  useEffect(() => {
    try {
      window.localStorage.setItem(ACCORDION_STORAGE_KEY, JSON.stringify(openSections));
    } catch {
      // ignore
    }
  }, [openSections]);

  const toggleSection = (id: AccordionKey) => {
    setOpenSections((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const allOpen = Object.values(openSections).every(Boolean);
  const toggleAllSections = () => {
    const next = !allOpen;
    setOpenSections({
      market: next,
      source: next,
      risk: next,
      strategies: next,
      params: next,
    });
  };

  const marketBadge = `${
    selectedSymbols.length === 1 ? primarySelectedSymbol : `${selectedSymbols.length} Parite`
  } · ${timeframeMode === 'strategy_default' ? 'OTO' : timeframe.toUpperCase()}`;

  const sourceBadge =
    source === 'archive'
      ? `${years >= 1 ? `${years}Y` : `${Math.round(years * 12)}A`} · ${
          readySelectedCount === selectedSymbols.length ? 'Hazır' : 'Eksik'
        }`
      : source === 'csv'
        ? `CSV · ${limit}`
        : `Canlı · ${limit}`;

  const activeShieldsCount = (useDynamicSpread ? 1 : 0) + (useNewsShield ? 1 : 0) + (killzoneOnly ? 1 : 0);
  const riskBadge = `$${Math.round(initialBalance / 1000)}K · %${riskPct} · ${tpR}R`;
  const stratBadge = `${selectedStrategies.length}/${strategies.length} Seçili`;
  const activeStratShort = activeStratMeta ? activeStratMeta.name.split(' ')[0] : '—';
  const activeStratTf = activeStratMeta
    ? (activeStratMeta.default_timeframe || activeStratMeta.recommended_timeframe || '1h').toUpperCase()
    : '1H';
  const paramsBadge = anyStratDirtyCount > 0 ? `${activeStratShort} · Teste Özel` : `${activeStratShort} · ${activeStratTf}`;

  return (
    <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5 space-y-2.5">
      {/* Başlık + Tümünü Aç/Daralt */}
      <div className="flex items-center justify-between gap-2 pb-1">
        <div className="flex items-center gap-2 text-xs font-semibold text-white">
          <BarChart3 className="h-4 w-4 text-blue-400" />
          Backtest Yapılandırması
        </div>
        <button
          type="button"
          onClick={toggleAllSections}
          className="rounded border border-slate-800 bg-[#070b12] px-2 py-0.5 text-[10px] text-slate-400 hover:border-slate-700 hover:text-slate-200"
        >
          {allOpen ? 'Tümünü Daralt' : 'Tümünü Aç'}
        </button>
      </div>

      {/* 1. Parite & Zaman Dilimi */}
      <AccordionSection
        id="market"
        title="Parite & Zaman Dilimi"
        badge={marketBadge}
        open={openSections.market}
        onToggle={toggleSection}
      >
        <div>
          <div className="flex items-center justify-between mb-1">
            <label className="text-[11px] text-slate-400">
              Pariteler ({selectedSymbols.length} seçili)
            </label>
            {source !== 'csv' && (
              <div className="flex items-center gap-1 text-[10px]">
                <button
                  type="button"
                  onClick={() => setSelectedSymbols([...SINYALCI_FIVE])}
                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-cyan-300 hover:border-cyan-500"
                  title="XAUUSD, EURUSD, GBPUSD, USDJPY, NAS100"
                >
                  5&apos;li
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedSymbols([...symbolOptions])}
                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-300 hover:border-blue-500"
                >
                  Tümü
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedSymbols([primarySelectedSymbol])}
                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-400 hover:text-white"
                >
                  Tekil
                </button>
              </div>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5 rounded-lg border border-slate-800 bg-[#070b12] p-2 max-h-28 overflow-y-auto">
            {symbolOptions.map((s) => {
              const active = selectedSymbols.includes(s);
              const ready = Boolean(archiveStatuses[s]?.ready);
              return (
                <button
                  key={s}
                  type="button"
                  onClick={() => toggleSymbol(s)}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-medium transition ${
                    active
                      ? 'border-blue-500/70 bg-blue-600/25 text-white'
                      : 'border-slate-800 bg-[#0d1320] text-slate-400 hover:text-slate-200'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${ready ? 'bg-emerald-400' : 'bg-amber-400'}`}
                    title={ready ? '4Y arşiv hazır' : 'Arşiv eksik'}
                  />
                  {s}
                </button>
              );
            })}
          </div>
        </div>

        <div>
          <div className="text-[11px] text-slate-400 mb-1">Zaman Dilimi Modu</div>
          <div className="grid grid-cols-2 gap-1">
            <button
              type="button"
              onClick={() => setTimeframeMode('strategy_default')}
              className={`rounded-md border py-1 text-[11px] font-medium transition ${
                timeframeMode === 'strategy_default'
                  ? 'border-blue-500/60 bg-blue-600 text-white'
                  : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
              }`}
              title="Her strateji Stratejiler sayfasındaki kendi varsayılan saatinde simüle edilir"
            >
              Strateji Varsayılanı
            </button>
            <button
              type="button"
              onClick={() => setTimeframeMode('fixed')}
              className={`rounded-md border py-1 text-[11px] font-medium transition ${
                timeframeMode === 'fixed'
                  ? 'border-blue-500/60 bg-blue-600 text-white'
                  : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
              }`}
              title="Tüm seçili stratejileri tek bir sabit zaman diliminde kıyasla"
            >
              Sabit Periyot
            </button>
          </div>
          {timeframeMode === 'fixed' ? (
            <select
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
            >
              {['5m', '15m', '30m', '1h', '4h', '1d'].map((tf) => (
                <option key={tf} value={tf}>
                  {tf.toUpperCase()}
                </option>
              ))}
            </select>
          ) : (
            <div className="mt-1.5 rounded-md border border-blue-500/25 bg-blue-500/5 px-2.5 py-1 text-[10px] text-blue-200/90">
              Varsayılan saatler:{' '}
              <span className="font-num font-semibold text-blue-300">
                {Array.from(
                  new Set(
                    strategies
                      .filter((s) => selectedStrategies.includes(s.id))
                      .map((s) => (s.default_timeframe || s.recommended_timeframe || '1h').toUpperCase())
                  )
                ).join(' · ') || '—'}
              </span>
            </div>
          )}
        </div>
      </AccordionSection>

      {/* 2. Veri Kaynağı & Tarihsel Arşiv */}
      <AccordionSection
        id="source"
        title="Veri Kaynağı & Arşiv"
        icon={<Database className="h-3.5 w-3.5 text-cyan-400 shrink-0" />}
        badge={sourceBadge}
        open={openSections.source}
        onToggle={toggleSection}
      >
        <div>
          <label className="text-[11px] text-slate-400">Veri Kaynağı</label>
          <select
            value={source}
            onChange={(e) => {
              const next = e.target.value as 'archive' | 'auto' | 'biquote' | 'yahoo' | 'csv';
              setSource(next);
              if (next === 'csv') {
                setSelectedSymbols(
                  csvName.toUpperCase().includes('EURUSD') ? ['EURUSD'] : [primarySelectedSymbol]
                );
              }
            }}
            className="mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
          >
            <option value="archive">Tarihsel Arşiv (4 Yıl · HistData + Biquote)</option>
            <option value="auto">Canlı Geçmiş (Hızlı)</option>
            <option value="csv">Yerel CSV Dosyası</option>
          </select>
        </div>

        {source === 'archive' && (
          <div className="space-y-2">
            <div>
              <div className="text-[11px] text-slate-400 mb-1">Test Dönemi</div>
              <div className="grid grid-cols-5 gap-1">
                {DURATION_PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    onClick={() => setYears(p.years)}
                    className={`rounded-md border py-1 text-[11px] font-medium transition ${
                      years === p.years
                        ? 'border-blue-500/60 bg-blue-600 text-white'
                        : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <div className="text-[11px] text-slate-400 mb-1">4H / 1D Mum Hizalama</div>
              <div className="grid grid-cols-2 gap-1">
                <button
                  type="button"
                  onClick={() => setCandleAlign('ny_close')}
                  className={`rounded-md border py-1 text-[11px] font-medium transition ${
                    candleAlign === 'ny_close'
                      ? 'border-blue-500/60 bg-blue-600 text-white'
                      : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                  }`}
                >
                  NY Close (TV)
                </button>
                <button
                  type="button"
                  onClick={() => setCandleAlign('utc')}
                  className={`rounded-md border py-1 text-[11px] font-medium transition ${
                    candleAlign === 'utc'
                      ? 'border-blue-500/60 bg-blue-600 text-white'
                      : 'border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                  }`}
                >
                  UTC 00:00
                </button>
              </div>
            </div>

            <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2 space-y-1.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-medium text-slate-200">
                  {selectedSymbols.length === 1
                    ? `${primarySelectedSymbol} Arşivi`
                    : `Seçili Arşivler (${selectedSymbols.length})`}
                </span>
                {selectedSymbols.length === 1 ? (
                  primaryArchiveStatus?.ready ? (
                    <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-400">
                      <CheckCircle2 className="h-3 w-3" />
                      {primaryArchiveStatus.coverage_years}Y Hazır
                    </span>
                  ) : (
                    <span className="text-[10px] text-amber-400">Eksik</span>
                  )
                ) : (
                  <span
                    className={`text-[10px] font-semibold ${
                      readySelectedCount === selectedSymbols.length ? 'text-emerald-400' : 'text-amber-400'
                    }`}
                  >
                    {readySelectedCount}/{selectedSymbols.length} Hazır
                  </span>
                )}
              </div>

              {selectedSymbols.length === 1 && primaryArchiveStatus?.ready && (
                <div className="font-num text-[10px] text-slate-400">
                  {primaryArchiveStatus.start_date?.slice(0, 10)} → {primaryArchiveStatus.end_date?.slice(0, 10)} ·{' '}
                  {(primaryArchiveStatus.bars_m1 / 1000).toFixed(0)}K ({primaryArchiveStatus.size_mb} MB)
                </div>
              )}

              <button
                type="button"
                onClick={() => handleSyncArchive(false)}
                disabled={syncingArchive}
                className="w-full inline-flex items-center justify-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 py-1 text-[11px] text-slate-200 hover:border-cyan-500 disabled:opacity-50"
              >
                <Download className={`h-3 w-3 ${syncingArchive ? 'animate-bounce' : ''}`} />
                {syncingArchive
                  ? 'İndiriliyor...'
                  : readySelectedCount === selectedSymbols.length
                    ? 'Seçili Eksik Ayları Güncelle'
                    : `Eksik Arşivleri İndir (${selectedSymbols.length - readySelectedCount} parite)`}
              </button>
            </div>
          </div>
        )}

        {source === 'csv' && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-[11px] text-slate-400">CSV Dosyası</label>
              <label className="inline-flex items-center gap-1 text-[11px] text-blue-400 hover:text-blue-300 cursor-pointer">
                <Upload className="h-3 w-3" />
                Yükle
                <input type="file" accept=".csv" onChange={handleUploadCsv} className="hidden" />
              </label>
            </div>
            <select
              value={csvName}
              onChange={(e) => setCsvName(e.target.value)}
              className="w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
            >
              {csvFiles.map((f) => (
                <option key={f.name} value={f.name}>
                  {f.name}
                </option>
              ))}
            </select>
          </div>
        )}

        {source !== 'archive' && (
          <div>
            <label className="text-[11px] text-slate-400">Mum Sayısı</label>
            <input
              type="number"
              min={120}
              max={10000}
              step={100}
              value={limit}
              onChange={(e) => setLimit(parseInt(e.target.value, 10) || 500)}
              className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
            />
          </div>
        )}
      </AccordionSection>

      {/* 3. Kasa, Risk & Kalkanlar */}
      <AccordionSection
        id="risk"
        title="Kasa, Risk & Kalkanlar"
        icon={<Shield className="h-3.5 w-3.5 text-emerald-400 shrink-0" />}
        badge={`${riskBadge} · ${activeShieldsCount}/3`}
        open={openSections.risk}
        onToggle={toggleSection}
      >
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="text-[10px] text-slate-400">Kasa ($)</label>
            <input
              type="number"
              value={initialBalance}
              onChange={(e) => setInitialBalance(parseFloat(e.target.value) || 50000)}
              className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[10px] text-slate-400">Risk (%)</label>
            <input
              type="number"
              step={0.1}
              value={riskPct}
              onChange={(e) => setRiskPct(parseFloat(e.target.value) || 1)}
              className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[10px] text-slate-400">Hedef R:R</label>
            <input
              type="number"
              step={0.25}
              value={tpR}
              onChange={(e) => setTpR(parseFloat(e.target.value) || 2)}
              className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-[10px] text-slate-400" title="Gerçek ECN ~0.35 bps">
              Komisyon (bps)
            </label>
            <input
              type="number"
              step={0.05}
              min={0}
              max={20}
              value={commissionBps}
              onChange={(e) => {
                const v = parseFloat(e.target.value);
                if (!Number.isNaN(v) && v >= 0) setCommissionBps(v);
              }}
              className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1 text-xs text-white"
            />
          </div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2 space-y-1.5">
          <label className="flex items-center justify-between text-[11px] text-slate-300 cursor-pointer">
            <span>Dinamik Seans Spread&apos;i</span>
            <input
              type="checkbox"
              checked={useDynamicSpread}
              onChange={(e) => setUseDynamicSpread(e.target.checked)}
              className="accent-blue-500"
            />
          </label>
          <label className="flex items-center justify-between text-[11px] text-slate-300 cursor-pointer">
            <span>4Y Haber Kalkanı ({newsEventsCount > 0 ? `${newsEventsCount} olay` : 'TV'})</span>
            <input
              type="checkbox"
              checked={useNewsShield}
              onChange={(e) => setUseNewsShield(e.target.checked)}
              className="accent-blue-500"
            />
          </label>
          <label className="flex items-center justify-between text-[11px] text-slate-300 cursor-pointer">
            <span>Sadece ICT Killzone (LDN/NY)</span>
            <input
              type="checkbox"
              checked={killzoneOnly}
              onChange={(e) => setKillzoneOnly(e.target.checked)}
              className="accent-blue-500"
            />
          </label>
          {newsEventsCount < 100 && (
            <button
              type="button"
              disabled={syncingNews}
              onClick={onSyncNews}
              className="w-full rounded border border-slate-700 py-1 text-[10px] text-cyan-300 hover:border-cyan-500 disabled:opacity-50"
            >
              {syncingNews ? 'Haber Arşivi İndiriliyor...' : '4 Yıllık Haber Takvimini İndir'}
            </button>
          )}
        </div>
      </AccordionSection>

      {/* 4. Karşılaştırılacak Stratejiler */}
      <AccordionSection
        id="strategies"
        title="Stratejiler"
        badge={stratBadge}
        open={openSections.strategies}
        onToggle={toggleSection}
      >
        <div className="flex items-center justify-between text-[10px]">
          <span className="text-slate-500">Test edilecek stratejileri seçin</span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setSelectedStrategies(strategies.map((s) => s.id))}
              className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-300 hover:border-blue-500"
            >
              Tümü
            </button>
            <button
              type="button"
              onClick={() => activeStratMeta && setSelectedStrategies([activeStratMeta.id])}
              className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-400 hover:text-white"
            >
              Tekil
            </button>
          </div>
        </div>
        <div className="space-y-1 max-h-48 overflow-y-auto pr-0.5">
          {strategies.map((s) => {
            const effTf = (s.default_timeframe || s.recommended_timeframe || '1h').toUpperCase();
            return (
              <label
                key={s.id}
                className="flex items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-[#070b12] px-2.5 py-1.5 text-xs cursor-pointer hover:border-slate-700"
              >
                <span className="text-slate-200 truncate">{s.name}</span>
                <span className="inline-flex items-center gap-1.5 shrink-0">
                  <span className="font-num rounded bg-slate-800/90 border border-slate-700/70 px-1.5 py-0.5 text-[10px] text-cyan-300">
                    {timeframeMode === 'strategy_default' ? effTf : timeframe.toUpperCase()}
                  </span>
                  <input
                    type="checkbox"
                    checked={selectedStrategies.includes(s.id)}
                    onChange={() => toggleStrat(s.id)}
                    className="accent-blue-500"
                  />
                </span>
              </label>
            );
          })}
        </div>
      </AccordionSection>

      {/* 5. Teste Özel Parametreler (Varsayılan olarak kaydedilemez) */}
      {activeStratMeta && (
        <AccordionSection
          id="params"
          title="Teste Özel Parametreler"
          icon={<Sliders className="h-3.5 w-3.5 text-amber-400 shrink-0" />}
          badge={paramsBadge}
          open={openSections.params}
          onToggle={toggleSection}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[10px] text-slate-400 leading-tight">
              Değişiklikler yalnız bu testte geçerlidir; sistem varsayılanlarını değiştirmez.
            </span>
            {isActiveStratDirty && (
              <span className="shrink-0 rounded bg-amber-500/15 border border-amber-500/40 px-1.5 py-0.5 text-[10px] text-amber-300">
                Teste Özel
              </span>
            )}
          </div>

          <div className="flex flex-wrap gap-1">
            {strategies
              .filter((s) => selectedStrategies.includes(s.id))
              .map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setActiveParamTab(s.id)}
                  className={`rounded px-2 py-0.5 text-[10px] ${
                    activeParamTab === s.id
                      ? 'bg-blue-500/20 text-blue-300 border border-blue-500/40'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  {s.name.split(' ')[0]}
                </button>
              ))}
          </div>

          <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5">
            <span className="text-[11px] text-slate-400">Varsayılan TF (Salt Okunur)</span>
            <span className="rounded border border-slate-700/80 bg-[#0d1320] px-2 py-0.5 text-[11px] font-num text-cyan-300">
              {activeStratTf}
            </span>
          </div>

          {(() => {
            const curRisk = riskMap[activeStratMeta.id] || { ...DEFAULT_RISK_CFG };
            const setRiskPatch = (patch: Partial<StrategyRiskConfig>) => {
              setRiskMap((prev) => ({
                ...prev,
                [activeStratMeta.id]: { ...(prev[activeStratMeta.id] || DEFAULT_RISK_CFG), ...patch },
              }));
            };
            return (
              <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2 space-y-1.5">
                <div className="text-[10px] font-medium text-slate-400">Teste Özel SL / TP</div>
                <div className="grid grid-cols-2 gap-1.5">
                  <div>
                    <label className="text-[9px] text-slate-500">SL Modu</label>
                    <select
                      value={curRisk.sl_mode}
                      onChange={(e) => {
                        const m = e.target.value as StrategyRiskConfig['sl_mode'];
                        setRiskPatch({
                          sl_mode: m,
                          sl_value:
                            m === 'strategy'
                              ? null
                              : curRisk.sl_value ?? (m === 'atr' ? 1.5 : m === 'pips' ? 20 : 0.5),
                        });
                      }}
                      className="mt-0.5 w-full rounded border border-slate-700 bg-[#0d1320] px-1.5 py-1 text-[10px] text-slate-200"
                    >
                      <option value="strategy">Yapısal SL</option>
                      <option value="atr">ATR (×ATR)</option>
                      <option value="pips">Sabit Pip</option>
                      <option value="pct">Yüzde (%)</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[9px] text-slate-500">
                      {curRisk.sl_mode === 'strategy' ? 'SL Değeri' : `SL (${curRisk.sl_mode.toUpperCase()})`}
                    </label>
                    <input
                      type="number"
                      disabled={curRisk.sl_mode === 'strategy'}
                      step={curRisk.sl_mode === 'pips' ? 1 : 0.1}
                      min={0.05}
                      placeholder={curRisk.sl_mode === 'strategy' ? 'Oto' : ''}
                      value={curRisk.sl_value ?? ''}
                      onChange={(e) => {
                        const v = parseFloat(e.target.value);
                        setRiskPatch({ sl_value: Number.isNaN(v) || v <= 0 ? null : v });
                      }}
                      className="font-num mt-0.5 w-full rounded border border-slate-700 bg-[#0d1320] px-1.5 py-1 text-[10px] text-rose-300 disabled:opacity-40"
                    />
                  </div>
                  <div>
                    <label className="text-[9px] text-slate-500">TP Modu</label>
                    <select
                      value={curRisk.tp_mode}
                      onChange={(e) => {
                        const m = e.target.value as StrategyRiskConfig['tp_mode'];
                        setRiskPatch({
                          tp_mode: m,
                          tp_value:
                            m === 'rr'
                              ? curRisk.tp_value
                              : curRisk.tp_value ?? (m === 'atr' ? 3.0 : m === 'pips' ? 40 : 1.0),
                        });
                      }}
                      className="mt-0.5 w-full rounded border border-slate-700 bg-[#0d1320] px-1.5 py-1 text-[10px] text-slate-200"
                    >
                      <option value="rr">R:R (×R)</option>
                      <option value="atr">ATR (×ATR)</option>
                      <option value="pips">Sabit Pip</option>
                      <option value="pct">Yüzde (%)</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-[9px] text-slate-500">
                      {curRisk.tp_mode === 'rr' ? `TP (Global ${tpR}R)` : `TP (${curRisk.tp_mode.toUpperCase()})`}
                    </label>
                    <input
                      type="number"
                      step={curRisk.tp_mode === 'pips' ? 1 : 0.25}
                      min={0.1}
                      placeholder={curRisk.tp_mode === 'rr' ? `${tpR}` : ''}
                      value={curRisk.tp_value ?? ''}
                      onChange={(e) => {
                        const v = parseFloat(e.target.value);
                        setRiskPatch({ tp_value: Number.isNaN(v) || v <= 0 ? null : v });
                      }}
                      className="font-num mt-0.5 w-full rounded border border-slate-700 bg-[#0d1320] px-1.5 py-1 text-[10px] text-emerald-300 placeholder:text-slate-600"
                    />
                  </div>
                </div>
              </div>
            );
          })()}

          <DynamicParamsForm
            fields={activeStratMeta.fields}
            values={paramMap[activeStratMeta.id] || activeStratMeta.defaults}
            onChange={(next) => {
              setParamMap((prev) => ({ ...prev, [activeStratMeta.id]: next }));
            }}
            compact
          />

          {isActiveStratDirty && (
            <button
              type="button"
              onClick={() => onRevertLocalDefaults(activeStratMeta)}
              className="w-full inline-flex items-center justify-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 py-1.5 text-[11px] text-slate-300 hover:border-blue-500 hover:text-white"
              title="Teste özel değişiklikleri geri alıp kayıtlı sistem varsayılanlarına dön"
            >
              <RotateCcw className="h-3 w-3" />
              Kayıtlı Varsayılanlara Dön
            </button>
          )}
        </AccordionSection>
      )}

      {/* Sabit Başlat Butonu */}
      <button
        type="button"
        onClick={onRun}
        disabled={running || syncingArchive}
        className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-blue-600 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
      >
        <Play className="h-3.5 w-3.5" />
        {running ? '4 Yıllık Simülasyon Çalışıyor...' : 'Backtest Başlat'}
      </button>
    </div>
  );
};
