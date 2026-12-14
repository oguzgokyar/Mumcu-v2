import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  BarChart2,
  Bot,
  Check,
  History,
  Link2,
  ListChecks,
  Play,
  Power,
  RefreshCw,
  RotateCcw,
  SlidersHorizontal,
  Unlock,
  XCircle,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  AuditEvent,
  OperationsSummary,
  SignalInspectKind,
  SignalItem,
  TradeItem,
} from '../types';
import { buildSignalsUrl, copyShareUrl } from '../utils/router';
import {
  formatDateTimeInTz,
  formatTimeInTz,
  type ChartTimezoneId,
} from '../utils/timezone';

interface Props {
  summary: OperationsSummary | null;
  timezone: ChartTimezoneId;
  initialBottomTab?: 'closed' | 'events';
  onBottomTabChange?: (subTab: 'closed' | 'events') => void;
  onSummaryUpdate: (s: OperationsSummary) => void;
  onInspectSignalRecord: (kind: SignalInspectKind, ref: string) => void;
  onOpenStrategySettings?: () => void;
}

export const AutopilotDesk: React.FC<Props> = ({
  summary,
  timezone,
  initialBottomTab = 'closed',
  onBottomTabChange,
  onSummaryUpdate,
  onInspectSignalRecord,
  onOpenStrategySettings,
}) => {
  const [positions, setPositions] = useState<TradeItem[]>([]);
  const [closedTrades, setClosedTrades] = useState<TradeItem[]>([]);
  const [signals, setSignals] = useState<SignalItem[]>([]);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [bottomTab, setBottomTab] = useState<'closed' | 'events'>(initialBottomTab);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  useEffect(() => {
    setBottomTab(initialBottomTab);
  }, [initialBottomTab]);

  const refreshAll = useCallback(async () => {
    try {
      const [sum, pos, trd, sig, aud] = await Promise.all([
        api.getSummary(),
        api.getPositions(),
        api.getTrades('CLOSED'),
        api.getSignals('ACTIVE'),
        api.getAudit(60),
      ]);
      onSummaryUpdate(sum);
      setPositions(pos.positions);
      setClosedTrades(trd.trades);
      setSignals(sig.signals);
      setAudit(aud.events);
    } catch (err) {
      setMessage((err as Error).message);
    }
  }, [onSummaryUpdate]);

  useEffect(() => {
    refreshAll();
    const t = window.setInterval(refreshAll, 6000);
    return () => window.clearInterval(t);
  }, [refreshAll]);

  const handleCopyItemLink = async (
    e: React.MouseEvent,
    kind: SignalInspectKind,
    ref: string,
    key: string
  ) => {
    e.stopPropagation();
    await copyShareUrl(buildSignalsUrl(kind, ref));
    setCopiedKey(key);
    window.setTimeout(() => {
      setCopiedKey((prev) => (prev === key ? null : prev));
    }, 1600);
  };

  const handleToggle = async () => {
    if (!summary) return;
    setBusy(true);
    try {
      const next = await api.toggleAutopilot(!summary.autopilot_enabled);
      onSummaryUpdate(next);
      setMessage(
        next.autopilot_enabled ? 'Paper Otopilot aktifleştirildi.' : 'Paper Otopilot durduruldu.'
      );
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

  const handleOverrideCircuit = async () => {
    setBusy(true);
    try {
      const res = await api.overrideCircuit();
      onSummaryUpdate(res);
      setMessage('Günlük devre kesici kilidi bugün için açıldı.');
      await refreshAll();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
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

  const handleClosePos = async (e: React.MouseEvent, id: number) => {
    e.stopPropagation();
    setBusy(true);
    try {
      await api.closePosition(id);
      await refreshAll();
    } catch (err) {
      setMessage((err as Error).message);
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
      const res = await api.resetWallet(summary?.initial_balance || 50000);
      onSummaryUpdate(res);
      setMessage('Paper cüzdan sıfırlandı.');
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const switchBottomTab = (next: 'closed' | 'events') => {
    setBottomTab(next);
    onBottomTabChange?.(next);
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
            <div className="flex flex-wrap items-center gap-2">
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
                <>
                  <span className="rounded-full bg-rose-500/15 border border-rose-500/40 px-2 py-0.5 text-[10px] font-semibold text-rose-300">
                    DEVRE KESİCİ KİLİTLİ
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleOverrideCircuit}
                    className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-semibold text-amber-300 hover:bg-amber-500/25"
                    title="Günlük zarar limiti kilidini bugün için kaldır"
                  >
                    <Unlock className="h-3 w-3" />
                    Kilidi Aç
                  </button>
                </>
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

          {onOpenStrategySettings && (
            <button
              type="button"
              onClick={onOpenStrategySettings}
              className="inline-flex items-center gap-1.5 rounded-lg border border-blue-500/35 bg-blue-500/10 px-3 py-2 text-xs font-medium text-blue-300 hover:bg-blue-500/20"
              title="Strateji Merkezi -> Otopilot Tarama & Kalkanlar ayarlarını aç"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Tarama &amp; Kalkan Ayarları
            </button>
          )}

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
            <span className="text-sm font-normal text-slate-500">
              / {summary?.max_open_positions ?? 5}
            </span>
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
            Kapalı: {summary?.closed_trades_count ?? 0} · Aktif Sinyal:{' '}
            {summary?.active_signals_count ?? 0}
          </div>
        </div>
      </div>

      {/* Orta Alan: Etkin Pozisyonlar (Sol) + Aktif Sinyaller (Sağ) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Açık Paper Pozisyonlar (Etkin İşlemler) */}
        <div className="lg:col-span-7 rounded-xl border border-slate-800/80 bg-[#0d1320] p-4">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Açık Paper Pozisyonlar ({positions.length})
            </h3>
            {positions.length > 0 && (
              <span className="text-[11px] text-slate-500">
                Grafik ve açıklamalı inceleme için karta tıklayın
              </span>
            )}
          </div>
          {positions.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 py-8 text-center text-xs text-slate-500">
              Şu an açık paper pozisyon yok. Otopilot açıldığında veya aktif sinyallere
              tıkladığınızda burada görünür.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {positions.map((pos) => {
                const copyKey = `pos-${pos.id}`;
                return (
                  <div
                    key={pos.id}
                    onClick={() => onInspectSignalRecord('position', String(pos.id))}
                    className="group cursor-pointer rounded-xl border border-slate-800 bg-[#090e18] p-3 flex flex-col gap-2 transition hover:border-blue-500/60"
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
                        <span className="font-semibold text-sm text-white group-hover:text-blue-400">
                          {pos.symbol}
                        </span>
                        <span className="font-num text-[11px] text-slate-500">
                          #{pos.id} · {pos.lot_size} lot
                        </span>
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

                    <div className="flex items-center justify-between gap-2 pt-1">
                      <span className="text-[11px] text-slate-400 truncate">
                        {pos.strategy_name} · {pos.timeframe.toUpperCase()}
                      </span>
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={(e) =>
                            handleCopyItemLink(e, 'position', String(pos.id), copyKey)
                          }
                          className="rounded-md border border-slate-800 p-1 text-slate-400 hover:border-blue-500 hover:text-white"
                          title="Etkin işlem paylaşım bağlantısını kopyala"
                        >
                          {copiedKey === copyKey ? (
                            <Check className="h-3.5 w-3.5 text-emerald-400" />
                          ) : (
                            <Link2 className="h-3.5 w-3.5" />
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={(e) => handleClosePos(e, pos.id)}
                          className="rounded-md border border-slate-700 px-2.5 py-1 text-[11px] text-slate-300 hover:border-rose-500 hover:text-rose-300"
                        >
                          Kapat
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Aktif Sinyaller */}
        <div className="lg:col-span-5 rounded-xl border border-slate-800/80 bg-[#0d1320] p-4">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 mb-3">
            Aktif Sinyaller ({signals.length})
          </h3>
          {signals.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-800 text-xs text-slate-500 py-8 text-center">
              Bekleyen aktif sinyal yok.
            </div>
          ) : (
            <div className="space-y-2">
              {signals.map((sig) => (
                <div
                  key={sig.id}
                  onClick={() => onInspectSignalRecord('signal', sig.signal_uid)}
                  className="cursor-pointer flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#090e18] px-3 py-2.5 transition hover:border-blue-500/50"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span
                      className={`rounded px-2 py-0.5 text-[11px] font-bold ${
                        sig.direction === 'BUY'
                          ? 'bg-emerald-500/15 text-emerald-400'
                          : 'bg-rose-500/15 text-rose-400'
                      }`}
                    >
                      {sig.direction}
                    </span>
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-white truncate">
                        {sig.symbol} ·{' '}
                        <span className="text-slate-400 font-normal">{sig.strategy_name}</span>
                      </div>
                      <div className="font-num text-[11px] text-slate-400">
                        Giriş {sig.entry_price} · SL {sig.stop_loss} · TP {sig.take_profit_1} · Skor{' '}
                        {sig.score}
                      </div>
                    </div>
                  </div>

                  <div
                    className="flex items-center gap-1.5"
                    onClick={(e) => e.stopPropagation()}
                  >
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
      </div>

      {/* Alt Sekmeli Kart: Son Kapalı Paper İşlemler + Otopilot Olay Günlüğü */}
      <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
          <div className="inline-flex rounded-lg border border-slate-800 bg-[#070b12] p-0.5">
            <button
              type="button"
              onClick={() => switchBottomTab('closed')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                bottomTab === 'closed'
                  ? 'bg-blue-600 text-white'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <History className="h-3.5 w-3.5" />
              Son Kapalı Paper İşlemler ({closedTrades.length})
            </button>
            <button
              type="button"
              onClick={() => switchBottomTab('events')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                bottomTab === 'events'
                  ? 'bg-blue-600 text-white'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <ListChecks className="h-3.5 w-3.5" />
              Otopilot Olay Günlüğü ({audit.length})
            </button>
          </div>

          {bottomTab === 'closed' && closedTrades.length > 0 && (
            <span className="text-[11px] text-slate-400">
              Grafiğini ve emir anındaki strateji açıklamasını görmek için işlem satırına tıklayın
            </span>
          )}
        </div>

        {bottomTab === 'closed' ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] text-slate-500">
                  <th className="py-2 pr-3">#</th>
                  <th className="py-2 pr-3">Sembol</th>
                  <th className="py-2 pr-3">Strateji</th>
                  <th className="py-2 pr-3">Yön</th>
                  <th className="py-2 pr-3 text-right">Giriş / Çıkış</th>
                  <th className="py-2 pr-3">Çıkış Nedeni</th>
                  <th className="py-2 pr-3">Kapanış Zamanı</th>
                  <th className="py-2 pr-3 text-right">PnL (R)</th>
                  <th className="py-2 text-right">Grafik / Link</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50">
                {closedTrades.slice(0, 30).map((t) => {
                  const copyKey = `trd-${t.id}`;
                  return (
                    <tr
                      key={t.id}
                      onClick={() => onInspectSignalRecord('trade', String(t.id))}
                      className="cursor-pointer transition hover:bg-blue-500/5"
                    >
                      <td className="py-2 pr-3 font-num text-slate-500">#{t.id}</td>
                      <td className="py-2 pr-3 font-semibold text-slate-200">{t.symbol}</td>
                      <td className="py-2 pr-3 text-slate-400">
                        {t.strategy_name}{' '}
                        <span className="text-[10px] text-slate-500">
                          ({t.timeframe.toUpperCase()})
                        </span>
                      </td>
                      <td className="py-2 pr-3">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            t.direction === 'BUY'
                              ? 'bg-emerald-500/15 text-emerald-400'
                              : 'bg-rose-500/15 text-rose-400'
                          }`}
                        >
                          {t.direction}
                        </span>
                      </td>
                      <td className="py-2 pr-3 text-right font-num text-slate-300">
                        {t.entry_price} → {t.exit_price}
                      </td>
                      <td className="py-2 pr-3 text-slate-300">
                        {t.exit_reason_label || t.exit_reason}
                      </td>
                      <td className="py-2 pr-3 font-num text-[11px] text-slate-400">
                        {formatDateTimeInTz(t.exit_time || t.entry_time, timezone)}
                      </td>
                      <td
                        className={`py-2 pr-3 text-right font-num font-semibold ${
                          (t.pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {(t.pnl ?? 0) >= 0 ? '+' : ''}${(t.pnl ?? 0).toFixed(2)}
                        {t.r_multiple != null && (
                          <span className="text-[10px] font-normal ml-1">
                            ({t.r_multiple >= 0 ? '+' : ''}
                            {t.r_multiple}R)
                          </span>
                        )}
                      </td>
                      <td className="py-2 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onInspectSignalRecord('trade', String(t.id));
                            }}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-blue-300 hover:border-blue-500 hover:text-white"
                            title="Sinyaller sayfasında grafikte ve açıklamalı olarak incele"
                          >
                            <BarChart2 className="h-3 w-3" />
                            İncele
                          </button>
                          <button
                            type="button"
                            onClick={(e) =>
                              handleCopyItemLink(e, 'trade', String(t.id), copyKey)
                            }
                            className="rounded border border-slate-800 p-1 text-slate-400 hover:border-blue-500 hover:text-white"
                            title="Bu geçmiş işlemin paylaşım bağlantısını kopyala"
                          >
                            {copiedKey === copyKey ? (
                              <Check className="h-3.5 w-3.5 text-emerald-400" />
                            ) : (
                              <Link2 className="h-3.5 w-3.5" />
                            )}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {closedTrades.length === 0 && (
                  <tr>
                    <td colSpan={9} className="py-6 text-center text-slate-500">
                      Henüz kapalı paper işlem yok.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
            {audit.map((ev) => {
              const hasLinkedItem = Boolean(ev.trade_id || ev.signal_uid);
              return (
                <div
                  key={ev.id}
                  onClick={() => {
                    if (ev.trade_id) {
                      onInspectSignalRecord('trade', String(ev.trade_id));
                    } else if (ev.signal_uid) {
                      onInspectSignalRecord('signal', ev.signal_uid);
                    }
                  }}
                  className={`rounded-lg border border-slate-800/70 bg-[#090e18] px-3 py-2 text-xs flex flex-wrap items-center justify-between gap-2 ${
                    hasLinkedItem ? 'cursor-pointer hover:border-blue-500/50' : ''
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-slate-500">
                      <span
                        className={`rounded px-1.5 py-0.5 font-semibold ${
                          ev.severity === 'SUCCESS'
                            ? 'bg-emerald-500/15 text-emerald-400'
                            : ev.severity === 'WARNING' || ev.severity === 'ERROR'
                              ? 'bg-amber-500/15 text-amber-300'
                              : 'bg-slate-800 text-slate-300'
                        }`}
                      >
                        {ev.category}
                      </span>
                      <span>{ev.event_type}</span>
                      {ev.symbol && <span className="text-slate-300 font-semibold">· {ev.symbol}</span>}
                    </div>
                    <div className="text-slate-200 mt-1">{ev.summary}</div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {hasLinkedItem && (
                      <span className="inline-flex items-center gap-1 rounded border border-slate-800 px-2 py-0.5 text-[10px] text-blue-300">
                        <BarChart2 className="h-3 w-3" />
                        Grafik
                      </span>
                    )}
                    <span className="font-num text-[11px] text-slate-500">
                      {formatTimeInTz(ev.ts, timezone)}
                    </span>
                  </div>
                </div>
              );
            })}
            {audit.length === 0 && (
              <div className="text-xs text-slate-500 text-center py-6">
                Henüz olay kaydı yok.
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
