import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Bot,
  Play,
  Power,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  AuditEvent,
  OperationsSummary,
  ShieldConfig,
  SignalItem,
  StrategyMeta,
  TradeItem,
} from '../types';

interface Props {
  summary: OperationsSummary | null;
  strategies: StrategyMeta[];
  onSummaryUpdate: (s: OperationsSummary) => void;
  onOpenLive: (symbol: string, strategyId: string, timeframe: string) => void;
  onOpenStrategySettings?: () => void;
}

export const AutopilotDesk: React.FC<Props> = ({
  summary,
  strategies,
  onSummaryUpdate,
  onOpenLive,
  onOpenStrategySettings,
}) => {
  const [positions, setPositions] = useState<TradeItem[]>([]);
  const [closedTrades, setClosedTrades] = useState<TradeItem[]>([]);
  const [signals, setSignals] = useState<SignalItem[]>([]);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [riskDraft, setRiskDraft] = useState({
    risk_pct: summary?.risk_pct ?? 1.0,
    max_open_positions: summary?.max_open_positions ?? 5,
    tp_r_multiple: summary?.tp_r_multiple ?? 2.0,
    scan_timeframe: summary?.scan_timeframe ?? '15m',
    enabled_strategies: summary?.enabled_strategies ?? strategies.map((s) => s.id),
  });

  const refreshAll = useCallback(async () => {
    try {
      const [sum, pos, trd, sig, aud] = await Promise.all([
        api.getSummary(),
        api.getPositions(),
        api.getTrades('CLOSED'),
        api.getSignals('ACTIVE'),
        api.getAudit(40),
      ]);
      onSummaryUpdate(sum);
      setPositions(pos.positions);
      setClosedTrades(trd.trades);
      setSignals(sig.signals);
      setAudit(aud.events);
      setRiskDraft({
        risk_pct: sum.risk_pct,
        max_open_positions: sum.max_open_positions,
        tp_r_multiple: sum.tp_r_multiple,
        scan_timeframe: sum.scan_timeframe,
        enabled_strategies: sum.enabled_strategies,
      });
    } catch (err) {
      setMessage((err as Error).message);
    }
  }, [onSummaryUpdate]);

  useEffect(() => {
    refreshAll();
    const t = window.setInterval(refreshAll, 6000);
    return () => window.clearInterval(t);
  }, [refreshAll]);

  const handleToggle = async () => {
    if (!summary) return;
    setBusy(true);
    try {
      const next = await api.toggleAutopilot(!summary.autopilot_enabled);
      onSummaryUpdate(next);
      setMessage(next.autopilot_enabled ? 'Paper Otopilot aktifleştirildi.' : 'Paper Otopilot durduruldu.');
      await refreshAll();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleScanNow = async () => {
    setBusy(true);
    try {
      await api.autopilotScanNow();
      await refreshAll();
      setMessage('Otopilot tarama döngüsü tamamlandı.');
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveRisk = async () => {
    if (!summary) return;
    setBusy(true);
    try {
      const res = await api.updateAutopilotConfig({
        enabled: summary.autopilot_enabled,
        initial_balance: summary.initial_balance,
        daily_drawdown_limit_pct: 3.0,
        min_signal_score: 70,
        include_open_stop_risk: true,
        ...riskDraft,
      });
      onSummaryUpdate(res.summary);
      setMessage('Otopilot ve strateji ayarları kaydedildi.');
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleShield = async (key: keyof ShieldConfig) => {
    if (!summary) return;
    const next: ShieldConfig = { ...summary.shields, [key]: !summary.shields[key] };
    await api.updateShields(next);
    await refreshAll();
  };

  const handleExecuteSignal = async (id: number) => {
    setBusy(true);
    try {
      await api.executeSignal(id, false);
      setMessage('Sinyal paper emir olarak açıldı.');
      await refreshAll();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleClosePos = async (id: number) => {
    setBusy(true);
    try {
      await api.closePosition(id);
      await refreshAll();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handlePanic = async () => {
    setBusy(true);
    try {
      const res = await api.panicClose();
      setMessage(`Acil kapatma tamamlandı (${res.closed_count} pozisyon kapatıldı).`);
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleResetWallet = async () => {
    setBusy(true);
    try {
      const res = await api.resetWallet(50000);
      onSummaryUpdate(res);
      setMessage('Paper cüzdan 50.000$ ile sıfırlandı.');
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const toggleStrategyInAutopilot = (sid: string) => {
    setRiskDraft((prev) => {
      const exists = prev.enabled_strategies.includes(sid);
      const next = exists
        ? prev.enabled_strategies.filter((x) => x !== sid)
        : [...prev.enabled_strategies, sid];
      return { ...prev, enabled_strategies: next.length ? next : [sid] };
    });
  };

  return (
    <div className="flex flex-col gap-4">
      {/* Üst Otopilot Kontrol Bannerı */}
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className={`rounded-xl p-2.5 ${
              summary?.autopilot_enabled
                ? 'bg-emerald-500/15 text-emerald-400'
                : 'bg-slate-800 text-slate-400'
            }`}
          >
            <Bot className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-white">Paper Trading Otopilot</h2>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                  summary?.autopilot_enabled
                    ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30'
                    : 'bg-slate-800 text-slate-400'
                }`}
              >
                {summary?.autopilot_enabled ? 'AKTİF' : 'BEKLEMEDE'}
              </span>
              {summary?.daily_circuit_breaker_active && (
                <span className="rounded-full bg-rose-500/15 border border-rose-500/40 px-2 py-0.5 text-[10px] font-semibold text-rose-300">
                  DEVRE KESİCİ KİLİTLİ
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400">
              Canlı fiyatlarla otomatik kağıt emir açılışı, risk bazlı lot hesabı ve tick bazlı SL/TP yönetimi.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleToggle}
            disabled={busy}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
              summary?.autopilot_enabled
                ? 'bg-amber-500/15 text-amber-300 border border-amber-500/40 hover:bg-amber-500/25'
                : 'bg-emerald-600 text-white hover:bg-emerald-500'
            }`}
          >
            <Power className="h-3.5 w-3.5" />
            {summary?.autopilot_enabled ? 'Otopilotu Durdur' : 'Otopilotu Başlat'}
          </button>

          <button
            onClick={handleScanNow}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-slate-200 hover:border-blue-500"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
            Şimdi Döngü Çalıştır
          </button>

          <button
            onClick={handlePanic}
            disabled={busy || positions.length === 0}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300 hover:bg-rose-500/20 disabled:opacity-40"
          >
            <AlertTriangle className="h-3.5 w-3.5" />
            Tümünü Kapat
          </button>

          <button
            onClick={handleResetWallet}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 px-3 py-2 text-xs text-slate-400 hover:text-white"
            title="Paper bakiyeyi ve işlemleri sıfırla"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Sıfırla
          </button>
        </div>
      </div>

      {message && (
        <div className="rounded-lg border border-blue-500/30 bg-blue-500/10 px-3 py-2 text-xs text-blue-200 flex items-center justify-between">
          <span>{message}</span>
          <button onClick={() => setMessage(null)} className="text-blue-300 hover:text-white">
            <XCircle className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* 4 KPI Kartı */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
          <div className="text-[11px] text-slate-400">Varlık (Equity)</div>
          <div className="font-num text-xl font-bold text-white mt-1">
            ${(summary?.equity ?? 50000).toLocaleString('en-US', { minimumFractionDigits: 2 })}
          </div>
          <div className="font-num text-[11px] text-slate-500 mt-0.5">
            Kasa: ${(summary?.balance ?? 50000).toLocaleString('en-US', { minimumFractionDigits: 2 })}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
          <div className="text-[11px] text-slate-400">Günlük Net / Limit</div>
          <div
            className={`font-num text-xl font-bold mt-1 ${
              (summary?.daily_net ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {(summary?.daily_net ?? 0) >= 0 ? '+' : ''}
            ${(summary?.daily_net ?? 0).toFixed(2)}
          </div>
          <div className="font-num text-[11px] text-slate-500 mt-0.5">
            Devre Kesici: ${(summary?.daily_loss_limit ?? -1500).toFixed(0)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
          <div className="text-[11px] text-slate-400">Açık Pozisyon / Risk</div>
          <div className="font-num text-xl font-bold text-white mt-1">
            {summary?.open_positions_count ?? 0}{' '}
            <span className="text-sm font-normal text-slate-500">/ {summary?.max_open_positions ?? 5}</span>
          </div>
          <div className="font-num text-[11px] text-amber-400 mt-0.5">
            Açık SL Riski: ${(summary?.open_stop_risk ?? 0).toFixed(2)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-3.5">
          <div className="text-[11px] text-slate-400">Kazanma Oranı</div>
          <div className="font-num text-xl font-bold text-blue-400 mt-1">
            {(summary?.win_rate_pct ?? 0).toFixed(1)}%
          </div>
          <div className="font-num text-[11px] text-slate-500 mt-0.5">
            Kapalı: {summary?.closed_trades_count ?? 0} · Aktif Sinyal: {summary?.active_signals_count ?? 0}
          </div>
        </div>
      </div>

      {/* Orta Alan: Açık Pozisyonlar + Aktif Sinyaller | Sağda Kalkan & Risk Ayarları */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-8 flex flex-col gap-4">
          {/* Açık Pozisyonlar */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                Açık Paper Pozisyonlar ({positions.length})
              </h3>
            </div>
            {positions.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-800 py-8 text-center text-xs text-slate-500">
                Şu an açık paper pozisyon yok. Otopilot açıldığında veya aşağıdaki aktif sinyallere tıkladığınızda burada görünür.
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {positions.map((pos) => (
                  <div
                    key={pos.id}
                    className="rounded-xl border border-slate-800 bg-[#090e18] p-3 flex flex-col gap-2"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            pos.direction === 'BUY'
                              ? 'bg-emerald-500/15 text-emerald-400'
                              : 'bg-rose-500/15 text-rose-400'
                          }`}
                        >
                          {pos.direction}
                        </span>
                        <button
                          onClick={() => onOpenLive(pos.symbol, pos.strategy_id, pos.timeframe)}
                          className="font-semibold text-sm text-white hover:text-blue-400"
                        >
                          {pos.symbol}
                        </button>
                        <span className="font-num text-[11px] text-slate-500">{pos.lot_size} lot</span>
                      </div>

                      <div
                        className={`font-num text-sm font-bold ${
                          (pos.unrealized_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {(pos.unrealized_pnl ?? 0) >= 0 ? '+' : ''}
                        ${(pos.unrealized_pnl ?? 0).toFixed(2)}{' '}
                        <span className="text-[10px] font-normal">({pos.r_multiple ?? 0}R)</span>
                      </div>
                    </div>

                    <div className="grid grid-cols-3 gap-1.5 text-[11px] font-num">
                      <div className="rounded bg-slate-900/80 px-2 py-1">
                        <div className="text-[9px] text-slate-500">Giriş</div>
                        <div className="text-slate-200">{pos.entry_price}</div>
                      </div>
                      <div className="rounded bg-slate-900/80 px-2 py-1">
                        <div className="text-[9px] text-slate-500">SL</div>
                        <div className="text-rose-400">{pos.stop_loss}</div>
                      </div>
                      <div className="rounded bg-slate-900/80 px-2 py-1">
                        <div className="text-[9px] text-slate-500">TP</div>
                        <div className="text-emerald-400">{pos.take_profit}</div>
                      </div>
                    </div>

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-[11px] text-slate-400 truncate">{pos.strategy_name}</span>
                      <button
                        onClick={() => handleClosePos(pos.id)}
                        className="rounded-md border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:border-rose-500 hover:text-rose-300"
                      >
                        Kapat
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Aktif Sinyaller */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-3">
              Aktif Sinyaller ({signals.length})
            </h3>
            {signals.length === 0 ? (
              <div className="text-xs text-slate-500 py-4 text-center">
                Bekleyen aktif sinyal yok.
              </div>
            ) : (
              <div className="space-y-2">
                {signals.map((sig) => (
                  <div
                    key={sig.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#090e18] px-3 py-2.5"
                  >
                    <div className="flex items-center gap-2.5">
                      <span
                        className={`rounded px-2 py-0.5 text-[11px] font-bold ${
                          sig.direction === 'BUY'
                            ? 'bg-emerald-500/15 text-emerald-400'
                            : 'bg-rose-500/15 text-rose-400'
                        }`}
                      >
                        {sig.direction}
                      </span>
                      <div>
                        <div className="text-xs font-semibold text-white">
                          {sig.symbol} · <span className="text-slate-400 font-normal">{sig.strategy_name}</span>
                        </div>
                        <div className="font-num text-[11px] text-slate-400">
                          Giriş {sig.entry_price} · SL {sig.stop_loss} · TP {sig.take_profit_1} · Skor {sig.score}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={() => handleExecuteSignal(sig.id)}
                        className="inline-flex items-center gap-1 rounded-md bg-blue-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-blue-500"
                      >
                        <Play className="h-3 w-3" />
                        Paper Emir Aç
                      </button>
                      <button
                        onClick={async () => {
                          await api.dismissSignal(sig.id);
                          await refreshAll();
                        }}
                        className="rounded-md border border-slate-800 px-2 py-1 text-xs text-slate-400 hover:text-white"
                      >
                        Reddet
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Kapalı İşlemler */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 overflow-x-auto">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-3">
              Son Kapalı Paper İşlemler ({closedTrades.length})
            </h3>
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] text-slate-500">
                  <th className="py-2 pr-3">Sembol</th>
                  <th className="py-2 pr-3">Strateji</th>
                  <th className="py-2 pr-3">Yön</th>
                  <th className="py-2 pr-3 text-right">Giriş / Çıkış</th>
                  <th className="py-2 pr-3">Çıkış</th>
                  <th className="py-2 text-right">PnL</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50">
                {closedTrades.slice(0, 15).map((t) => (
                  <tr key={t.id}>
                    <td className="py-2 pr-3 font-semibold text-slate-200">{t.symbol}</td>
                    <td className="py-2 pr-3 text-slate-400">{t.strategy_name}</td>
                    <td className="py-2 pr-3">
                      <span className={t.direction === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}>
                        {t.direction}
                      </span>
                    </td>
                    <td className="py-2 pr-3 text-right font-num text-slate-300">
                      {t.entry_price} → {t.exit_price}
                    </td>
                    <td className="py-2 pr-3 text-slate-400">{t.exit_reason}</td>
                    <td
                      className={`py-2 text-right font-num font-semibold ${
                        (t.pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                      }`}
                    >
                      {(t.pnl ?? 0) >= 0 ? '+' : ''}${(t.pnl ?? 0).toFixed(2)}
                    </td>
                  </tr>
                ))}
                {closedTrades.length === 0 && (
                  <tr>
                    <td colSpan={6} className="py-6 text-center text-slate-500">
                      Henüz kapalı paper işlem yok.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Sağ Sütun: Merkezi Tarama & Kalkan Özeti + Olay Günlüğü */}
        <div className="lg:col-span-4 flex flex-col gap-4">
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-200">
                <ShieldCheck className="h-4 w-4 text-blue-400" />
                Aktif Tarama &amp; Kalkan Özeti
              </div>
              {onOpenStrategySettings && (
                <button
                  type="button"
                  onClick={onOpenStrategySettings}
                  className="rounded-md border border-blue-500/40 bg-blue-500/10 px-2.5 py-1 text-[11px] font-medium text-blue-300 hover:bg-blue-500/20"
                >
                  Düzenle →
                </button>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2 text-[11px] font-num">
              <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-2">
                <div className="text-[10px] font-sans text-slate-500">Tarama Modu</div>
                <div className="text-slate-200 mt-0.5 font-sans font-medium">
                  {summary?.scan_timeframe_mode === 'fixed'
                    ? `Sabit (${(summary?.scan_timeframe || '15m').toUpperCase()})`
                    : 'Strateji Saati'}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-2">
                <div className="text-[10px] font-sans text-slate-500">Tarama Sıklığı</div>
                <div className="text-slate-200 mt-0.5">{summary?.scan_interval_sec ?? 20} sn</div>
              </div>
              <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-2">
                <div className="text-[10px] font-sans text-slate-500">Risk / Hedef R:R</div>
                <div className="text-slate-200 mt-0.5">
                  %{summary?.risk_pct ?? 1} · {summary?.tp_r_multiple ?? 2}R
                </div>
              </div>
              <div className="rounded-lg border border-slate-800/80 bg-[#090e18] px-2.5 py-2">
                <div className="text-[10px] font-sans text-slate-500">Aktif Stratejiler</div>
                <div className="text-slate-200 mt-0.5">{summary?.enabled_strategies?.length ?? strategies.length}</div>
              </div>
            </div>

            <div className="border-t border-slate-800 pt-3 space-y-2">
              <div className="text-[11px] text-slate-400">Hızlı Kalkan Anahtarları</div>
              <label className="flex items-center justify-between text-xs text-slate-300 cursor-pointer">
                <span>Takvim &amp; Rollover Kalkanı</span>
                <input
                  type="checkbox"
                  checked={summary?.shields.calendar_guard_enabled ?? true}
                  onChange={() => handleToggleShield('calendar_guard_enabled')}
                  className="accent-emerald-500"
                />
              </label>
              <label className="flex items-center justify-between text-xs text-slate-300 cursor-pointer">
                <span>Yüksek Etkili Haber Kalkanı</span>
                <input
                  type="checkbox"
                  checked={summary?.shields.news_guard_enabled ?? true}
                  onChange={() => handleToggleShield('news_guard_enabled')}
                  className="accent-emerald-500"
                />
              </label>
            </div>

            {onOpenStrategySettings && (
              <button
                type="button"
                onClick={onOpenStrategySettings}
                className="w-full rounded-lg border border-slate-700 bg-slate-900 py-1.5 text-xs text-slate-200 hover:border-blue-500"
              >
                Tüm Strateji, Tarama &amp; Kalkan Ayarlarını Aç
              </button>
            )}
          </div>

          {/* Canlı Olay Günlüğü */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-2.5">
              Otopilot Olay Günlüğü
            </h3>
            <div className="space-y-2 max-h-[340px] overflow-y-auto pr-1">
              {audit.map((ev) => (
                <div
                  key={ev.id}
                  className="rounded-lg border border-slate-800/70 bg-[#090e18] px-2.5 py-2 text-[11px]"
                >
                  <div className="flex items-center justify-between text-[10px] text-slate-500">
                    <span>{ev.category} · {ev.event_type}</span>
                    <span className="font-num">{new Date(ev.ts).toLocaleTimeString('tr-TR')}</span>
                  </div>
                  <div className="text-slate-200 mt-0.5">{ev.summary}</div>
                </div>
              ))}
              {audit.length === 0 && (
                <div className="text-xs text-slate-500 text-center py-4">Henüz olay kaydı yok.</div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
