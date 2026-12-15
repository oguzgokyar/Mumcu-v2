import React from 'react';
import { Bot, Save, ShieldCheck } from 'lucide-react';
import type { GlobalSettings } from '../../types';

const SCAN_TIMEFRAMES = ['5m', '15m', '30m', '1h', '4h', '1d'];
const SCAN_INTERVALS = [
  { sec: 10, label: '10 sn' },
  { sec: 15, label: '15 sn' },
  { sec: 30, label: '30 sn' },
  { sec: 60, label: '1 dk' },
  { sec: 180, label: '3 dk' },
  { sec: 300, label: '5 dk' },
];

interface Props {
  globalDraft: GlobalSettings;
  setGlobalDraft: React.Dispatch<React.SetStateAction<GlobalSettings | null>>;
  apActiveCount: number;
  busy: boolean;
  onSaveGlobal: () => void;
}

export const GlobalSettingsTab: React.FC<Props> = ({
  globalDraft,
  setGlobalDraft,
  apActiveCount,
  busy,
  onSaveGlobal,
}) => {
  return (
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
                onClick={onSaveGlobal}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-5 py-2.5 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                {busy ? 'Kaydediliyor...' : 'Tarama & Kalkan Ayarlarını Kaydet'}
              </button>
            </div>
          </div>
        </div>
  );
};
