import React, { useEffect, useState } from 'react';
import {
  Bot,
  CheckCircle2,
  Code2,
  FlaskConical,
  Layers,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { DynamicParamsForm } from '../components/DynamicParamsForm';
import { api } from '../services/api';
import type { GlobalSettings, OperationsSummary, StrategyMeta, StrategyRiskConfig } from '../types';

const DEFAULT_RISK_CFG: StrategyRiskConfig = {
  sl_mode: 'strategy',
  sl_value: null,
  tp_mode: 'rr',
  tp_value: null,
};

const TIMEFRAMES = ['1m', '5m', '15m', '30m', '1h', '4h', '1d'];
const SCAN_TIMEFRAMES = ['5m', '15m', '30m', '1h', '4h', '1d'];
const SCAN_INTERVALS = [
  { label: '15 sn', sec: 15 },
  { label: '20 sn', sec: 20 },
  { label: '30 sn', sec: 30 },
  { label: '1 dk', sec: 60 },
  { label: '3 dk', sec: 180 },
  { label: '5 dk', sec: 300 },
];

interface Props {
  strategies: StrategyMeta[];
  globalSettings: GlobalSettings | null;
  initialSubTab?: 'catalog' | 'global';
  initialSelectedStrategyId?: string;
  onRouteChange?: (subTab: 'catalog' | 'global', selectedId?: string) => void;
  onRefreshAll: () => Promise<void>;
  onGlobalUpdated: (settings: GlobalSettings, summary?: OperationsSummary) => void;
}

export const StrategiesPage: React.FC<Props> = ({
  strategies,
  globalSettings,
  initialSubTab = 'catalog',
  initialSelectedStrategyId,
  onRouteChange,
  onRefreshAll,
  onGlobalUpdated,
}) => {
  const [subTab, setSubTab] = useState<'catalog' | 'global'>(initialSubTab);
  const [selectedId, setSelectedId] = useState<string>(
    initialSelectedStrategyId || strategies[0]?.id || ''
  );
  const [draftParams, setDraftParams] = useState<Record<string, unknown>>({});
  const [draftTf, setDraftTf] = useState<string>('15m');
  const [draftEnabled, setDraftEnabled] = useState<boolean>(true);
  const [draftAutopilot, setDraftAutopilot] = useState<boolean>(true);
  const [draftRisk, setDraftRisk] = useState<StrategyRiskConfig>({ ...DEFAULT_RISK_CFG });

  const [globalDraft, setGlobalDraft] = useState<GlobalSettings | null>(globalSettings);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  // Modüler Strateji Ekleme / Kod Düzenleme Modalı
  const [editorOpen, setEditorOpen] = useState(false);
  const [editorOverwriteId, setEditorOverwriteId] = useState<string | null>(null);
  const [editorReadOnly, setEditorReadOnly] = useState(false);
  const [editorCode, setEditorCode] = useState('');
  const [templates, setTemplates] = useState<
    Array<{ id: string; name: string; description: string; code: string }>
  >([]);
  const [dryRunResult, setDryRunResult] = useState<{
    ok: boolean;
    message: string;
  } | null>(null);

  useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);

  useEffect(() => {
    if (
      initialSelectedStrategyId &&
      strategies.some((s) => s.id === initialSelectedStrategyId)
    ) {
      setSelectedId(initialSelectedStrategyId);
    }
  }, [initialSelectedStrategyId, strategies]);

  useEffect(() => {
    if (globalSettings) setGlobalDraft(globalSettings);
  }, [globalSettings]);

  useEffect(() => {
    if (strategies.length > 0 && !strategies.some((s) => s.id === selectedId)) {
      setSelectedId(strategies[0].id);
    }
  }, [strategies, selectedId]);

  const selected = strategies.find((s) => s.id === selectedId) || strategies[0] || null;

  useEffect(() => {
    if (!selected) return;
    setDraftParams({ ...selected.defaults, ...selected.current_params });
    setDraftTf(selected.default_timeframe || selected.recommended_timeframe || '15m');
    setDraftEnabled(selected.enabled);
    setDraftAutopilot(selected.autopilot_enabled ?? true);
    setDraftRisk(
      selected.risk_config ? { ...DEFAULT_RISK_CFG, ...selected.risk_config } : { ...DEFAULT_RISK_CFG }
    );
  }, [selected]);

  useEffect(() => {
    api
      .getStrategyTemplates()
      .then((r) => setTemplates(r.templates))
      .catch(() => {});
  }, []);

  const flash = (kind: 'ok' | 'err', text: string) => {
    setNotice({ kind, text });
  };

  const handleSaveStrategyDefaults = async () => {
    if (!selected) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.updateStrategySettings(selected.id, {
        enabled: draftEnabled,
        autopilot_enabled: draftAutopilot,
        default_timeframe: draftTf,
        params: draftParams,
        risk_config: draftRisk,
      });
      await onRefreshAll();
      flash(
        'ok',
        `${selected.name} varsayılanları kaydedildi ve tüm modüllere (Canlı, Tarayıcı, Otopilot, Backtest) uygulandı.`
      );
    } catch (e) {
      flash('err', (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleQuickToggle = async (
    strat: StrategyMeta,
    patch: { enabled?: boolean; autopilot_enabled?: boolean }
  ) => {
    setBusy(true);
    setNotice(null);
    try {
      await api.updateStrategySettings(strat.id, patch);
      await onRefreshAll();
    } catch (e) {
      flash('err', (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleResetStrategy = async () => {
    if (!selected) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.resetStrategyDefaults(selected.id);
      await onRefreshAll();
      flash('ok', `${selected.name} fabrika varsayılanlarına sıfırlandı.`);
    } catch (e) {
      flash('err', (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteCustom = async (strat: StrategyMeta) => {
    if (strat.is_builtin) return;
    if (!window.confirm(`"${strat.name}" özel stratejisi diskten kalıcı olarak silinsin mi?`)) return;
    setBusy(true);
    setNotice(null);
    try {
      await api.deleteCustomStrategy(strat.id);
      await onRefreshAll();
      flash('ok', `${strat.name} sistemden kaldırıldı.`);
    } catch (e) {
      flash('err', (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const openNewStrategyModal = () => {
    setEditorOverwriteId(null);
    setEditorReadOnly(false);
    setEditorCode(templates[0]?.code || '');
    setDryRunResult(null);
    setEditorOpen(true);
  };

  const openSourceModal = async (strat: StrategyMeta) => {
    try {
      const res = await api.getStrategySource(strat.id);
      setEditorOverwriteId(res.is_builtin ? null : strat.id);
      setEditorReadOnly(res.is_builtin);
      setEditorCode(res.code);
      setDryRunResult(null);
      setEditorOpen(true);
    } catch (e) {
      flash('err', (e as Error).message);
    }
  };

  const handleUploadPyFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setEditorCode(text);
    setDryRunResult(null);
  };

  const handleDryRun = async () => {
    setBusy(true);
    setDryRunResult(null);
    try {
      const res = await api.validateCustomStrategy(editorCode, editorOverwriteId);
      setDryRunResult({
        ok: true,
        message: `Doğrulama başarılı: "${res.metadata.name}" (${res.metadata.id}) · Dry-run: ${res.dry_run.stage_code} (skor ${res.dry_run.score})`,
      });
    } catch (e) {
      setDryRunResult({ ok: false, message: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveCustomCode = async () => {
    setBusy(true);
    setDryRunResult(null);
    try {
      const res = await api.saveCustomStrategy(editorCode, editorOverwriteId);
      await onRefreshAll();
      setSelectedId(res.strategy_id);
      setEditorOpen(false);
      flash('ok', `Modüler strateji eklendi: ${res.strategy.name} (${res.file_name})`);
    } catch (e) {
      setDryRunResult({ ok: false, message: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveGlobal = async () => {
    if (!globalDraft) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await api.updateGlobalSettings(globalDraft);
      onGlobalUpdated(res.settings, res.summary);
      await onRefreshAll();
      flash(
        'ok',
        'Otopilot tarama periyodu, global risk/backtest varsayılanları ve güvenlik kalkanları kaydedildi.'
      );
    } catch (e) {
      flash('err', (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const activeCount = strategies.filter((s) => s.enabled).length;
  const apActiveCount = strategies.filter((s) => s.enabled && (s.autopilot_enabled ?? true)).length;

  return (
    <div className="flex flex-col gap-4">
      {/* Üst Başlık ve Alt Sekme Geçişi */}
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="rounded-xl bg-blue-500/15 p-2.5 text-blue-400">
            <SlidersHorizontal className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-white">Strateji & Sistem Varsayılanları Merkezi</h2>
            <p className="text-xs text-slate-400">
              Burada yapılan değişiklikler Canlı Takip, Çoklu Tarayıcı, Paper Otopilot ve Backtest ekranlarında otomatik geçerli olur.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-800 bg-[#070b12] p-0.5">
            <button
              type="button"
              onClick={() => {
                setSubTab('catalog');
                onRouteChange?.('catalog', selectedId);
              }}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                subTab === 'catalog' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
            >
              <Layers className="h-3.5 w-3.5" />
              Stratejiler ({activeCount}/{strategies.length})
            </button>
            <button
              type="button"
              onClick={() => {
                setSubTab('global');
                onRouteChange?.('global');
              }}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                subTab === 'global' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              Otopilot Tarama & Kalkanlar
            </button>
          </div>

          <button
            type="button"
            onClick={openNewStrategyModal}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            <Plus className="h-3.5 w-3.5" />
            Yeni Strateji Ekle
          </button>
        </div>
      </div>

      {notice && (
        <div
          className={`rounded-lg border px-3.5 py-2.5 text-xs flex items-center justify-between ${
            notice.kind === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
              : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
          }`}
        >
          <span>{notice.text}</span>
          <button onClick={() => setNotice(null)} className="opacity-70 hover:opacity-100">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* ALT SEKME 1: STRATEJİ KATALOĞU & VARSAYILANLAR */}
      {subTab === 'catalog' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Sol: Modüler Strateji Listesi */}
          <div className="lg:col-span-5 xl:col-span-4 flex flex-col gap-2.5">
            <div className="flex items-center justify-between px-1">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Yüklü Stratejiler ({strategies.length})
              </span>
              <button
                type="button"
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api.reloadStrategies();
                    await onRefreshAll();
                    flash('ok', 'Strateji klasörü yeniden tarandı.');
                  } finally {
                    setBusy(false);
                  }
                }}
                className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-white"
              >
                <RefreshCw className={`h-3 w-3 ${busy ? 'animate-spin' : ''}`} />
                Klasörü Tara
              </button>
            </div>

            {strategies.map((s) => {
              const isSel = selected?.id === s.id;
              return (
                <div
                  key={s.id}
                  onClick={() => setSelectedId(s.id)}
                  className={`cursor-pointer rounded-xl border p-3.5 transition ${
                    isSel
                      ? 'border-blue-500/60 bg-blue-500/10'
                      : 'border-slate-800/80 bg-[#0d1320] hover:border-slate-700'
                  } ${!s.enabled ? 'opacity-60' : ''}`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-xs font-semibold text-white">{s.name}</span>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                            s.is_builtin
                              ? 'bg-slate-800 text-slate-400'
                              : 'bg-purple-500/20 text-purple-300 border border-purple-500/30'
                          }`}
                        >
                          {s.is_builtin ? 'Yerleşik' : 'Özel'}
                        </span>
                        {s.has_custom_defaults && (
                          <span className="rounded bg-blue-500/20 px-1.5 py-0.5 text-[9px] text-blue-300">
                            Özelleştirildi
                          </span>
                        )}
                      </div>
                      <div className="font-num text-[10px] text-slate-500 mt-0.5">
                        {s.id} · Varsayılan Grafik:{' '}
                        <span className="text-amber-300">
                          {(s.default_timeframe || s.recommended_timeframe || '15m').toUpperCase()}
                        </span>
                      </div>
                    </div>

                    {!s.is_builtin && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDeleteCustom(s);
                        }}
                        className="rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-400"
                        title="Özel stratejiyi sil"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>

                  {/* Hızlı Aktif / Otopilot Anahtarları */}
                  <div
                    className="mt-2.5 pt-2 border-t border-slate-800/70 flex items-center justify-between gap-2 text-[11px]"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <label className="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={s.enabled}
                        onChange={(e) => handleQuickToggle(s, { enabled: e.target.checked })}
                        className="accent-emerald-500"
                      />
                      <span>Sistemde Aktif</span>
                    </label>
                    <label className="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer">
                      <input
                        type="checkbox"
                        disabled={!s.enabled}
                        checked={s.enabled && (s.autopilot_enabled ?? true)}
                        onChange={(e) => handleQuickToggle(s, { autopilot_enabled: e.target.checked })}
                        className="accent-blue-500"
                      />
                      <span>Otopilot</span>
                    </label>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Sağ: Seçili Strateji Varsayılan Düzenleyici */}
          <div className="lg:col-span-7 xl:col-span-8">
            {selected ? (
              <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800/80 pb-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-base font-bold text-white">{selected.name}</h3>
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                        {selected.category}
                      </span>
                    </div>
                    <p className="text-xs text-slate-400 mt-1 leading-relaxed">{selected.description}</p>
                    <div className="flex flex-wrap items-center gap-1.5 mt-2">
                      <span className="font-num text-[10px] text-slate-500">{selected.file_name}</span>
                      {selected.required_indicators.map((ind) => (
                        <span
                          key={ind}
                          className="rounded border border-slate-800 bg-[#070b12] px-1.5 py-0.5 font-num text-[10px] text-slate-400"
                        >
                          {ind}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => openSourceModal(selected)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-200 hover:border-blue-500"
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      {selected.is_builtin ? 'Kodu İncele' : 'Kodu Düzenle'}
                    </button>
                    {!selected.is_builtin && (
                      <button
                        type="button"
                        onClick={() => handleDeleteCustom(selected)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-xs text-rose-300 hover:bg-rose-500/20"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Sil
                      </button>
                    )}
                  </div>
                </div>

                {/* Varsayılan Zaman Dilimi + Sistem & Otopilot Durumu */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div className="rounded-lg border border-slate-800 bg-[#090e18] p-3">
                    <div className="text-[11px] text-slate-400 mb-1.5">
                      Varsayılan Kokpit / Tarama Saati
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {TIMEFRAMES.map((tf) => (
                        <button
                          key={tf}
                          type="button"
                          onClick={() => setDraftTf(tf)}
                          className={`rounded px-2 py-1 text-[11px] font-medium transition ${
                            draftTf === tf
                              ? 'bg-blue-600 text-white'
                              : 'border border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                          }`}
                        >
                          {tf.toUpperCase()}
                        </button>
                      ))}
                    </div>
                    {selected.factory_timeframe && (
                      <div className="text-[10px] text-slate-500 mt-1.5">
                        Fabrika önerisi: {selected.factory_timeframe.toUpperCase()}
                      </div>
                    )}
                  </div>

                  <label className="rounded-lg border border-slate-800 bg-[#090e18] p-3 flex items-center justify-between cursor-pointer">
                    <div>
                      <div className="text-xs font-medium text-slate-200">Sistemde Aktif</div>
                      <div className="text-[10px] text-slate-500 mt-0.5">
                        Kapatılırsa Kokpit, Tarayıcı ve Backtest&apos;ten gizlenir
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      checked={draftEnabled}
                      onChange={(e) => setDraftEnabled(e.target.checked)}
                      className="h-4 w-4 accent-emerald-500"
                    />
                  </label>

                  <label className="rounded-lg border border-slate-800 bg-[#090e18] p-3 flex items-center justify-between cursor-pointer">
                    <div>
                      <div className="text-xs font-medium text-slate-200">Otopilotta Kullan</div>
                      <div className="text-[10px] text-slate-500 mt-0.5">
                        Otopilot açıkken bu stratejiden otomatik emir aç
                      </div>
                    </div>
                    <input
                      type="checkbox"
                      disabled={!draftEnabled}
                      checked={draftEnabled && draftAutopilot}
                      onChange={(e) => setDraftAutopilot(e.target.checked)}
                      className="h-4 w-4 accent-blue-500"
                    />
                  </label>
                </div>

                {/* Stratejiye Özel Varsayılan SL / TP Politikası */}
                <div className="rounded-lg border border-slate-800 bg-[#090e18] p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-200">
                      Stratejiye Özel Varsayılan SL / TP
                    </span>
                    <span className="text-[10px] text-slate-500">
                      Boş bırakılırsa yapısal SL ve global R:R kullanılır
                    </span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div className="flex items-center gap-2">
                      <div className="flex-1">
                        <label className="text-[10px] text-slate-400">Stop Loss (SL) Modu</label>
                        <select
                          value={draftRisk.sl_mode}
                          onChange={(e) => {
                            const m = e.target.value as StrategyRiskConfig['sl_mode'];
                            setDraftRisk((prev) => ({
                              ...prev,
                              sl_mode: m,
                              sl_value:
                                m === 'strategy'
                                  ? null
                                  : prev.sl_value ?? (m === 'atr' ? 1.5 : m === 'pips' ? 20 : 0.5),
                            }));
                          }}
                          className="mt-1 w-full rounded-md border border-slate-700 bg-[#070b12] px-2 py-1 text-xs text-slate-100"
                        >
                          <option value="strategy">Strateji Yapısal SL</option>
                          <option value="atr">ATR Çarpanı (×ATR)</option>
                          <option value="pips">Sabit Pip</option>
                          <option value="pct">Yüzde (%)</option>
                        </select>
                      </div>
                      {draftRisk.sl_mode !== 'strategy' && (
                        <div className="w-24">
                          <label className="text-[10px] text-slate-400">SL Değeri</label>
                          <input
                            type="number"
                            step={draftRisk.sl_mode === 'pips' ? 1 : 0.1}
                            min={0.05}
                            value={draftRisk.sl_value ?? ''}
                            onChange={(e) => {
                              const v = parseFloat(e.target.value);
                              setDraftRisk((prev) => ({
                                ...prev,
                                sl_value: Number.isNaN(v) || v <= 0 ? null : v,
                              }));
                            }}
                            className="font-num mt-1 w-full rounded-md border border-slate-700 bg-[#070b12] px-2 py-1 text-xs text-rose-300"
                          />
                        </div>
                      )}
                    </div>

                    <div className="flex items-center gap-2">
                      <div className="flex-1">
                        <label className="text-[10px] text-slate-400">Take Profit (TP) Modu</label>
                        <select
                          value={draftRisk.tp_mode}
                          onChange={(e) => {
                            const m = e.target.value as StrategyRiskConfig['tp_mode'];
                            setDraftRisk((prev) => ({
                              ...prev,
                              tp_mode: m,
                              tp_value:
                                m === 'rr'
                                  ? prev.tp_value
                                  : prev.tp_value ?? (m === 'atr' ? 3.0 : m === 'pips' ? 40 : 1.0),
                            }));
                          }}
                          className="mt-1 w-full rounded-md border border-slate-700 bg-[#070b12] px-2 py-1 text-xs text-slate-100"
                        >
                          <option value="rr">R:R Çarpanı (×R)</option>
                          <option value="atr">ATR Çarpanı (×ATR)</option>
                          <option value="pips">Sabit Pip</option>
                          <option value="pct">Yüzde (%)</option>
                        </select>
                      </div>
                      <div className="w-24">
                        <label className="text-[10px] text-slate-400">
                          {draftRisk.tp_mode === 'rr' ? 'TP (R)' : 'TP Değeri'}
                        </label>
                        <input
                          type="number"
                          step={draftRisk.tp_mode === 'pips' ? 1 : 0.25}
                          min={0.1}
                          placeholder={draftRisk.tp_mode === 'rr' ? 'Global' : ''}
                          value={draftRisk.tp_value ?? ''}
                          onChange={(e) => {
                            const v = parseFloat(e.target.value);
                            setDraftRisk((prev) => ({
                              ...prev,
                              tp_value: Number.isNaN(v) || v <= 0 ? null : v,
                            }));
                          }}
                          className="font-num mt-1 w-full rounded-md border border-slate-700 bg-[#070b12] px-2 py-1 text-xs text-emerald-300 placeholder:text-slate-600"
                        />
                      </div>
                    </div>
                  </div>
                </div>

                {/* Dinamik Strateji Parametre Varsayılanları */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-200">
                      Varsayılan Strateji Parametreleri
                    </span>
                    <span className="text-[11px] text-slate-500">
                      Kaydedildiğinde Canlı, Tarayıcı, Otopilot ve Backtest&apos;te geçerli olur
                    </span>
                  </div>
                  <DynamicParamsForm
                    fields={selected.fields}
                    values={draftParams}
                    onChange={setDraftParams}
                  />
                </div>

                {/* Kaydet & Sıfırla */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-slate-800/80">
                  <button
                    type="button"
                    onClick={handleResetStrategy}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 px-3 py-2 text-xs text-slate-400 hover:text-white"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Fabrika Ayarlarına Sıfırla
                  </button>

                  <button
                    type="button"
                    onClick={handleSaveStrategyDefaults}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
                  >
                    <Save className="h-3.5 w-3.5" />
                    {busy ? 'Kaydediliyor...' : 'Varsayılanları Kaydet (Tüm Sisteme Uygula)'}
                  </button>
                </div>
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-slate-800 p-10 text-center text-xs text-slate-500">
                Düzenlemek için soldan bir strateji seçin.
              </div>
            )}
          </div>
        </div>
      )}

      {/* ALT SEKME 2: OTOPİLOT TARAMA PERİYODU, GLOBAL VARSAYILANLAR VE KALKANLAR */}
      {subTab === 'global' && globalDraft && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Otopilot Tarama Periyodu */}
          <div className="lg:col-span-6 rounded-xl border border-slate-800/80 bg-[#0d1320] p-5 space-y-4">
            <div className="flex items-center gap-2 text-xs font-semibold text-white">
              <Bot className="h-4 w-4 text-emerald-400" />
              Otopilot Tarama Periyodu & Döngüsü
            </div>

            <div>
              <label className="text-[11px] text-slate-400">Tarama Zaman Dilimi Modu</label>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 mt-1.5">
                <button
                  type="button"
                  onClick={() =>
                    setGlobalDraft((p) => (p ? { ...p, scan_timeframe_mode: 'strategy_recommended' } : p))
                  }
                  className={`rounded-lg border p-3 text-left transition ${
                    globalDraft.scan_timeframe_mode === 'strategy_recommended'
                      ? 'border-blue-500/60 bg-blue-500/15 text-white'
                      : 'border-slate-800 bg-[#090e18] text-slate-400 hover:border-slate-700'
                  }`}
                >
                  <div className="text-xs font-semibold">Her Strateji Kendi Saatinde</div>
                  <div className="text-[10px] opacity-80 mt-0.5">
                    BOS/OB 15M, Sweep/Full 1H, RSI(2) 1D kendi varsayılanında taranır
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setGlobalDraft((p) => (p ? { ...p, scan_timeframe_mode: 'fixed' } : p))
                  }
                  className={`rounded-lg border p-3 text-left transition ${
                    globalDraft.scan_timeframe_mode === 'fixed'
                      ? 'border-blue-500/60 bg-blue-500/15 text-white'
                      : 'border-slate-800 bg-[#090e18] text-slate-400 hover:border-slate-700'
                  }`}
                >
                  <div className="text-xs font-semibold">Sabit Periyot</div>
                  <div className="text-[10px] opacity-80 mt-0.5">
                    Tüm aktif stratejiler seçilen tek zaman diliminde taranır
                  </div>
                </button>
              </div>
            </div>

            {globalDraft.scan_timeframe_mode === 'fixed' && (
              <div>
                <label className="text-[11px] text-slate-400">Sabit Tarama Zaman Dilimi</label>
                <div className="flex flex-wrap gap-1.5 mt-1.5">
                  {SCAN_TIMEFRAMES.map((tf) => (
                    <button
                      key={tf}
                      type="button"
                      onClick={() => setGlobalDraft((p) => (p ? { ...p, scan_timeframe: tf } : p))}
                      className={`rounded-md px-3 py-1.5 text-xs font-medium ${
                        globalDraft.scan_timeframe === tf
                          ? 'bg-blue-600 text-white'
                          : 'border border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                      }`}
                    >
                      {tf.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div>
              <label className="text-[11px] text-slate-400">
                Arka Plan Tarama Sıklığı ({globalDraft.scan_interval_sec} saniye)
              </label>
              <div className="flex flex-wrap gap-1.5 mt-1.5">
                {SCAN_INTERVALS.map((opt) => (
                  <button
                    key={opt.sec}
                    type="button"
                    onClick={() => setGlobalDraft((p) => (p ? { ...p, scan_interval_sec: opt.sec } : p))}
                    className={`rounded-md px-2.5 py-1 text-xs font-num ${
                      globalDraft.scan_interval_sec === opt.sec
                        ? 'bg-emerald-600 text-white'
                        : 'border border-slate-800 bg-[#070b12] text-slate-400 hover:text-white'
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <p className="text-[10px] text-slate-500 mt-1">
                Otopilot arka plan döngüsü bu aralıkla tüm izleme listesini ve {apActiveCount} aktif stratejiyi tarar.
              </p>
            </div>

            {/* Global Risk & Backtest Varsayılanları */}
            <div className="border-t border-slate-800 pt-4 space-y-3">
              <div className="text-xs font-semibold text-white">Global Risk & Backtest Varsayılanları</div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                <div>
                  <label className="text-[10px] text-slate-400">Başlangıç Kasası ($)</label>
                  <input
                    type="number"
                    value={globalDraft.initial_balance}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, initial_balance: parseFloat(e.target.value) || 50000 } : p))
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">İşlem Riski (%)</label>
                  <input
                    type="number"
                    step={0.1}
                    min={0.1}
                    max={5}
                    value={globalDraft.risk_pct}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, risk_pct: parseFloat(e.target.value) || 1 } : p))
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Hedef R:R (TP1)</label>
                  <input
                    type="number"
                    step={0.25}
                    min={0.5}
                    max={10}
                    value={globalDraft.tp_r_multiple}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, tp_r_multiple: parseFloat(e.target.value) || 2 } : p))
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Komisyon (bps)</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0}
                    max={20}
                    value={globalDraft.commission_bps}
                    onChange={(e) => {
                      const v = parseFloat(e.target.value);
                      if (!Number.isNaN(v)) setGlobalDraft((p) => (p ? { ...p, commission_bps: v } : p));
                    }}
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Max Açık İşlem</label>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={globalDraft.max_open_positions}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, max_open_positions: parseInt(e.target.value, 10) || 5 } : p))
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Devre Kesici (%)</label>
                  <input
                    type="number"
                    step={0.5}
                    min={0.5}
                    max={50}
                    value={globalDraft.daily_drawdown_limit_pct}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p ? { ...p, daily_drawdown_limit_pct: parseFloat(e.target.value) || 3 } : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Min Sinyal Skoru</label>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    value={globalDraft.min_signal_score}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, min_signal_score: parseInt(e.target.value, 10) || 70 } : p))
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
                <label className="flex items-center justify-between rounded-lg border border-slate-800 bg-[#090e18] px-3 py-2 text-xs text-slate-300 cursor-pointer">
                  <span>Dinamik Seans Spread&apos;i</span>
                  <input
                    type="checkbox"
                    checked={globalDraft.use_dynamic_spread}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, use_dynamic_spread: e.target.checked } : p))
                    }
                    className="accent-blue-500"
                  />
                </label>
                <label className="flex items-center justify-between rounded-lg border border-slate-800 bg-[#090e18] px-3 py-2 text-xs text-slate-300 cursor-pointer">
                  <span>Sadece ICT Killzone (LDN/NY)</span>
                  <input
                    type="checkbox"
                    checked={globalDraft.killzone_only}
                    onChange={(e) =>
                      setGlobalDraft((p) => (p ? { ...p, killzone_only: e.target.checked } : p))
                    }
                    className="accent-blue-500"
                  />
                </label>
                <label className="sm:col-span-2 flex items-center justify-between rounded-lg border border-slate-800 bg-[#090e18] px-3 py-2 text-xs text-slate-300 cursor-pointer">
                  <div>
                    <div>Açık SL Riskini Günlük Limite Dahil Et</div>
                    <div className="text-[10px] text-slate-500">
                      Devre kesici hesabında anlık yüzen PnL yerine açık işlemlerin tam SL riskini düşer
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={globalDraft.include_open_stop_risk}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p ? { ...p, include_open_stop_risk: e.target.checked } : p
                      )
                    }
                    className="h-4 w-4 accent-blue-500"
                  />
                </label>
              </div>
            </div>
          </div>

          {/* Güvenlik Kalkanları */}
          <div className="lg:col-span-6 rounded-xl border border-slate-800/80 bg-[#0d1320] p-5 flex flex-col justify-between gap-4">
            <div className="space-y-4">
              <div className="flex items-center gap-2 text-xs font-semibold text-white">
                <ShieldCheck className="h-4 w-4 text-blue-400" />
                Güvenlik Kalkanları (Canlı Otopilot + Backtest)
              </div>

              <div className="space-y-2">
                <label className="flex items-center justify-between rounded-lg border border-slate-800 bg-[#090e18] px-3.5 py-2.5 cursor-pointer">
                  <div>
                    <div className="text-xs font-medium text-slate-200">Piyasa Takvimi & Rollover Kalkanı</div>
                    <div className="text-[10px] text-slate-500">
                      Hafta sonu, günlük 20:50–21:15 UTC rollover ve CME bakım aralarında yeni girişi engeller
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={globalDraft.shields.calendar_guard_enabled}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p ? { ...p, shields: { ...p.shields, calendar_guard_enabled: e.target.checked } } : p
                      )
                    }
                    className="h-4 w-4 accent-emerald-500"
                  />
                </label>

                {globalDraft.shields.calendar_guard_enabled && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pl-2">
                    <label className="flex items-center justify-between rounded-lg border border-slate-800/80 bg-[#070b12] px-3 py-2 text-xs text-slate-300 cursor-pointer">
                      <span>Resmi Tatillerde Girişi Engelle</span>
                      <input
                        type="checkbox"
                        checked={globalDraft.shields.block_holidays ?? true}
                        onChange={(e) =>
                          setGlobalDraft((p) =>
                            p
                              ? {
                                  ...p,
                                  shields: { ...p.shields, block_holidays: e.target.checked },
                                }
                              : p
                          )
                        }
                        className="accent-emerald-500"
                      />
                    </label>
                    <label className="flex items-center justify-between rounded-lg border border-slate-800/80 bg-[#070b12] px-3 py-2 text-xs text-slate-300 cursor-pointer">
                      <span>Hafta Açılış Boşluğunu Engelle</span>
                      <input
                        type="checkbox"
                        checked={globalDraft.shields.block_weekly_open ?? true}
                        onChange={(e) =>
                          setGlobalDraft((p) =>
                            p
                              ? {
                                  ...p,
                                  shields: { ...p.shields, block_weekly_open: e.target.checked },
                                }
                              : p
                          )
                        }
                        className="accent-emerald-500"
                      />
                    </label>
                  </div>
                )}

                <label className="flex items-center justify-between rounded-lg border border-slate-800 bg-[#090e18] px-3.5 py-2.5 cursor-pointer">
                  <div>
                    <div className="text-xs font-medium text-slate-200">
                      Yüksek Etkili Haber Kalkanı (TradingView)
                    </div>
                    <div className="text-[10px] text-slate-500">
                      NFP, CPI, FOMC, ECB gibi yüksek etkili haber pencerelerinde yeni emir açılışını engeller
                    </div>
                  </div>
                  <input
                    type="checkbox"
                    checked={globalDraft.shields.news_guard_enabled}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p ? { ...p, shields: { ...p.shields, news_guard_enabled: e.target.checked } } : p
                      )
                    }
                    className="h-4 w-4 accent-emerald-500"
                  />
                </label>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                <div>
                  <label className="text-[10px] text-slate-400">Haber Öncesi (dk)</label>
                  <input
                    type="number"
                    min={0}
                    max={240}
                    value={globalDraft.shields.news_before_min}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p
                          ? { ...p, shields: { ...p.shields, news_before_min: parseInt(e.target.value, 10) || 0 } }
                          : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Haber Sonrası (dk)</label>
                  <input
                    type="number"
                    min={0}
                    max={240}
                    value={globalDraft.shields.news_after_min}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p
                          ? { ...p, shields: { ...p.shields, news_after_min: parseInt(e.target.value, 10) || 0 } }
                          : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Yeniden Giriş Cooldown (dk)</label>
                  <input
                    type="number"
                    step={1}
                    min={0}
                    max={1440}
                    value={globalDraft.shields.reentry_cooldown_min}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p
                          ? {
                              ...p,
                              shields: { ...p.shields, reentry_cooldown_min: parseFloat(e.target.value) || 0 },
                            }
                          : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Max Fiyat Kayması (ATR)</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0.05}
                    max={3}
                    value={globalDraft.shields.max_feed_drift_atr}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p
                          ? {
                              ...p,
                              shields: { ...p.shields, max_feed_drift_atr: parseFloat(e.target.value) || 0.35 },
                            }
                          : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Aynı Bölge TTL (saat)</label>
                  <input
                    type="number"
                    min={1}
                    max={720}
                    value={globalDraft.shields.zone_reuse_ttl_hours}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p
                          ? {
                              ...p,
                              shields: { ...p.shields, zone_reuse_ttl_hours: parseInt(e.target.value, 10) || 168 },
                            }
                          : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-[10px] text-slate-400">Max Sinyal Fiyat Sapması (R)</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0.05}
                    max={3}
                    value={globalDraft.shields.max_signal_drift_r ?? 0.25}
                    onChange={(e) =>
                      setGlobalDraft((p) =>
                        p
                          ? {
                              ...p,
                              shields: {
                                ...p.shields,
                                max_signal_drift_r: parseFloat(e.target.value) || 0.25,
                              },
                            }
                          : p
                      )
                    }
                    className="font-num mt-1 w-full rounded-lg border border-slate-800 bg-[#070b12] px-2.5 py-1.5 text-xs text-white"
                  />
                </div>
              </div>

              <label className="flex items-center justify-between rounded-lg border border-slate-800 bg-[#090e18] px-3.5 py-2.5 cursor-pointer">
                <div>
                  <div className="text-xs font-medium text-slate-200">
                    Sinyal Ömrünü Sonraki H1 Kapanışıyla Sınırla
                  </div>
                  <div className="text-[10px] text-slate-500">
                    Bekleyen aktif sinyalin son geçerlilik süresini izleyen saatlik mum kapanışıyla sınırlar
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={globalDraft.shields.cap_at_next_h1_close ?? true}
                  onChange={(e) =>
                    setGlobalDraft((p) =>
                      p
                        ? {
                            ...p,
                            shields: { ...p.shields, cap_at_next_h1_close: e.target.checked },
                          }
                        : p
                    )
                  }
                  className="h-4 w-4 accent-emerald-500"
                />
              </label>
            </div>

            <div className="pt-3 border-t border-slate-800 flex justify-end">
              <button
                type="button"
                onClick={handleSaveGlobal}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                {busy ? 'Kaydediliyor...' : 'Tarama & Kalkan Ayarlarını Kaydet'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* MODÜLER STRATEJİ EKLEME / KOD DÜZENLEME MODALI */}
      {editorOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
          <div className="w-full max-w-4xl rounded-2xl border border-slate-800 bg-[#0b101b] shadow-2xl flex flex-col max-h-[90vh] overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
              <div>
                <h3 className="text-sm font-bold text-white">
                  {editorReadOnly
                    ? 'Yerleşik Strateji Kaynak Kodu (Salt Okunur)'
                    : editorOverwriteId
                      ? `Özel Stratejiyi Düzenle (${editorOverwriteId})`
                      : 'Yeni Modüler Strateji Ekle (BaseStrategy)'}
                </h3>
                <p className="text-[11px] text-slate-400">
                  Kaydetmeden önce otomatik AST sözdizimi ve 230 sentetik mumla dry-run doğrulaması yapılır.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setEditorOpen(false)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {!editorReadOnly && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/70 bg-[#080d17] px-5 py-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-slate-400 mr-1">Şablon:</span>
                  {templates.map((tpl) => (
                    <button
                      key={tpl.id}
                      type="button"
                      onClick={() => {
                        setEditorCode(tpl.code);
                        setDryRunResult(null);
                      }}
                      className="rounded-md border border-slate-800 bg-[#0d1320] px-2.5 py-1 text-[11px] text-slate-300 hover:border-blue-500 hover:text-white"
                    >
                      {tpl.name}
                    </button>
                  ))}
                </div>

                <label className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-blue-300 hover:border-blue-500 cursor-pointer">
                  <Upload className="h-3.5 w-3.5" />
                  .py Dosyası Yükle
                  <input type="file" accept=".py" onChange={handleUploadPyFile} className="hidden" />
                </label>
              </div>
            )}

            <div className="flex-1 overflow-auto p-4">
              <textarea
                value={editorCode}
                readOnly={editorReadOnly}
                onChange={(e) => setEditorCode(e.target.value)}
                spellCheck={false}
                className="w-full h-[420px] rounded-xl border border-slate-800 bg-[#060910] p-3.5 font-num text-xs text-slate-200 leading-relaxed focus:border-blue-500 focus:outline-none resize-none"
              />

              {dryRunResult && (
                <div
                  className={`mt-3 rounded-lg border px-3.5 py-2 text-xs flex items-center gap-2 ${
                    dryRunResult.ok
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                  }`}
                >
                  {dryRunResult.ok && <CheckCircle2 className="h-4 w-4 shrink-0" />}
                  <span>{dryRunResult.message}</span>
                </div>
              )}
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3">
              <button
                type="button"
                onClick={() => setEditorOpen(false)}
                className="rounded-lg border border-slate-800 px-3.5 py-1.5 text-xs text-slate-400 hover:text-white"
              >
                Kapat
              </button>
              {!editorReadOnly && (
                <>
                  <button
                    type="button"
                    onClick={handleDryRun}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-3.5 py-1.5 text-xs font-medium text-cyan-300 hover:bg-cyan-500/20 disabled:opacity-50"
                  >
                    <FlaskConical className="h-3.5 w-3.5" />
                    Doğrula (Dry-Run)
                  </button>
                  <button
                    type="button"
                    onClick={handleSaveCustomCode}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    <Save className="h-3.5 w-3.5" />
                    Kaydet &amp; Sisteme Ekle
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
