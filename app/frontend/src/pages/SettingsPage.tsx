import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  CloudUpload,
  Database,
  Download,
  ExternalLink,
  GitBranch,
  GitCommit,
  HardDrive,
  Loader2,
  RefreshCw,
  Rocket,
  Server,
  ShieldAlert,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  DeployTriggerResponse,
  SystemInfoResponse,
  UpdateCheckResponse,
} from '../types';

interface Props {
  onUpdateDetected?: (aheadBy: number) => void;
  onSettingsImported?: () => Promise<void> | void;
}

function formatUptime(sec: number): string {
  if (sec < 60) return `${sec} sn`;
  const mins = Math.floor(sec / 60);
  if (mins < 60) return `${mins} dk`;
  const hrs = Math.floor(mins / 60);
  const remMin = mins % 60;
  if (hrs < 24) return `${hrs} sa ${remMin} dk`;
  const days = Math.floor(hrs / 24);
  const remHr = hrs % 24;
  return `${days} gün ${remHr} sa`;
}

function formatIsoDate(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString('tr-TR', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function SettingsPage({ onUpdateDetected, onSettingsImported }: Props) {
  const [info, setInfo] = useState<SystemInfoResponse | null>(null);
  const [updateCheck, setUpdateCheck] = useState<UpdateCheckResponse | null>(null);
  const [loadingInfo, setLoadingInfo] = useState(true);
  const [checking, setChecking] = useState(false);
  const [deploying, setDeploying] = useState(false);
  const [confirmDeploy, setConfirmDeploy] = useState(false);
  const [deployInfo, setDeployInfo] = useState<DeployTriggerResponse | null>(null);
  const [waitingNewCommit, setWaitingNewCommit] = useState<string | null>(null);
  const [newVersionReady, setNewVersionReady] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err' | 'info'; text: string } | null>(null);
  const [importing, setImporting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadSystemInfo = useCallback(async () => {
    try {
      const res = await api.getSystemInfo();
      if (!res || !res.app || !res.database) {
        setInfo(null);
        setBanner({
          type: 'err',
          text: 'Sistem bilgisi uç noktası (/api/v1/system/info) eski backend sürümünde bulunamadı. Lütfen SMC Studio sunucusunu yeniden başlatın.',
        });
        return;
      }
      setInfo(res);
      if (res.last_update_check) {
        setUpdateCheck(res.last_update_check);
        onUpdateDetected?.(res.last_update_check.update_available ? Math.max(1, res.last_update_check.ahead_by) : 0);
      }
      if (res.last_deploy_trigger) {
        setDeployInfo(res.last_deploy_trigger);
      }
    } catch (err) {
      setBanner({ type: 'err', text: `Sistem bilgisi alınamadı: ${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setLoadingInfo(false);
    }
  }, [onUpdateDetected]);

  useEffect(() => {
    loadSystemInfo();
  }, [loadSystemInfo]);

  // Güncelleme tetiklendikten sonra yeni commit'in ayağa kalkmasını yokla
  useEffect(() => {
    if (!waitingNewCommit) return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const fresh = await api.getSystemInfo();
        if (cancelled) return;
        setInfo(fresh);
        const currentCommit = fresh.app.commit || '';
        if (currentCommit && currentCommit !== waitingNewCommit) {
          setWaitingNewCommit(null);
          setNewVersionReady(fresh.app.short_commit || currentCommit.slice(0, 7));
          onUpdateDetected?.(0);
        }
      } catch {
        // Konteyner geçişi sırasında kısa bağlantı kesintisi normaldir
      }
    }, 5000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [waitingNewCommit, onUpdateDetected]);

  const handleCheckUpdates = async (force = true) => {
    setChecking(true);
    setBanner(null);
    try {
      const res = await api.checkSystemUpdates(force);
      setUpdateCheck(res);
      onUpdateDetected?.(res.update_available ? Math.max(1, res.ahead_by) : 0);
      if (res.status === 'error' && res.error) {
        setBanner({ type: 'err', text: res.error });
      }
    } catch (err) {
      setBanner({ type: 'err', text: err instanceof Error ? err.message : String(err) });
    } finally {
      setChecking(false);
    }
  };

  const handleTriggerDeploy = async () => {
    setDeploying(true);
    setConfirmDeploy(false);
    setBanner(null);
    try {
      const res = await api.triggerSystemDeploy();
      setDeployInfo(res);
      setBanner({ type: 'ok', text: res.message });
      if (res.previous_commit) {
        setWaitingNewCommit(res.previous_commit);
      }
    } catch (err) {
      setBanner({ type: 'err', text: err instanceof Error ? err.message : String(err) });
    } finally {
      setDeploying(false);
    }
  };

  const handleExportSettings = async () => {
    setBanner(null);
    try {
      const bundle = await api.exportSystemSettings();
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      a.download = `smc_studio_settings_${stamp}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setBanner({ type: 'ok', text: 'Ayarlar JSON dosyası olarak indirildi.' });
    } catch (err) {
      setBanner({ type: 'err', text: `Ayarlar dışa aktarılamadı: ${err instanceof Error ? err.message : String(err)}` });
    }
  };

  const handleImportFile = async (ev: React.ChangeEvent<HTMLInputElement>) => {
    const file = ev.target.files?.[0];
    ev.target.value = '';
    if (!file) return;
    setImporting(true);
    setBanner(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as Record<string, unknown>;
      const res = await api.importSystemSettings(parsed);
      setBanner({
        type: 'ok',
        text: `Ayarlar içe aktarıldı (${res.updated_keys.join(', ')}).`,
      });
      await onSettingsImported?.();
      await loadSystemInfo();
    } catch (err) {
      setBanner({
        type: 'err',
        text: `İçe aktarma başarısız: ${err instanceof Error ? err.message : String(err)}`,
      });
    } finally {
      setImporting(false);
    }
  };

  if (loadingInfo && !info) {
    return (
      <div className="flex items-center justify-center py-20 text-slate-400 gap-2 text-sm">
        <Loader2 className="h-4 w-4 animate-spin" />
        <span>Sistem bilgileri yükleniyor...</span>
      </div>
    );
  }

  const isDocker = info?.app?.runtime_env === 'docker';
  const integrations = info?.integrations;
  const dbStats = info?.database;

  return (
    <div className="space-y-4">
      {/* Üst Başlık */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-white tracking-tight">Sistem & Güncelleme Ayarları</h1>
          <p className="text-xs text-slate-400">
            GitHub sürüm takibi, Coolify güvenli dağıtım tetikleyici, VPS sağlık durumu ve veritabanı yedekleme.
          </p>
        </div>
        <button
          onClick={() => loadSystemInfo()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-[#0d1320] px-3 py-1.5 text-xs text-slate-300 hover:border-slate-700 hover:text-white"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          <span>Durumu Yenile</span>
        </button>
      </div>

      {/* Yeni Sürüm Yayında Bildirimi */}
      {newVersionReady && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm text-emerald-300">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>
              Yeni sürüm (<span className="font-mono font-semibold">{newVersionReady}</span>) VPS üzerinde yayına alındı!
            </span>
          </div>
          <button
            onClick={() => window.location.reload()}
            className="rounded-lg bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
          >
            Sayfayı Yenile
          </button>
        </div>
      )}

      {/* Bilgilendirme / Hata Banner */}
      {banner && (
        <div
          className={`rounded-xl border px-4 py-3 text-xs flex items-center justify-between gap-3 ${
            banner.type === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
              : banner.type === 'err'
              ? 'border-rose-500/30 bg-rose-500/10 text-rose-300'
              : 'border-blue-500/30 bg-blue-500/10 text-blue-300'
          }`}
        >
          <span>{banner.text}</span>
          <button onClick={() => setBanner(null)} className="text-slate-400 hover:text-white">
            Kapat
          </button>
        </div>
      )}

      {/* Ana 2 Sütunlu Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* SOL: GitHub Sürüm Kontrolü & Coolify Güncelleme */}
        <section className="lg:col-span-7 rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Rocket className="h-4 w-4 text-blue-400" />
              <h2 className="text-sm font-semibold text-white">GitHub Sürüm Kontrolü & Güncelleme</h2>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium border ${
                isDocker
                  ? 'border-cyan-500/30 bg-cyan-500/10 text-cyan-300'
                  : 'border-amber-500/30 bg-amber-500/10 text-amber-300'
              }`}
            >
              {isDocker ? 'VPS / Docker Ortamı' : 'Yerel Geliştirme'}
            </span>
          </div>

          {/* Kurulu Sürüm Kartları */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500">Sürüm</div>
              <div className="mt-1 text-sm font-bold text-white font-num">v{info?.app?.version || '2.0.0'}</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 flex items-center gap-1">
                <GitCommit className="h-3 w-3" /> Commit
              </div>
              <div className="mt-1 text-sm font-mono font-semibold text-blue-300">
                {info?.app?.short_commit || 'Bilinmiyor'}
              </div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 flex items-center gap-1">
                <GitBranch className="h-3 w-3" /> Dal
              </div>
              <div className="mt-1 text-sm font-mono text-slate-200">{info?.app?.branch || 'master'}</div>
            </div>
            <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500">Tarih</div>
              <div className="mt-1 text-[11px] text-slate-300 font-num">
                {formatIsoDate(info?.app?.build_time || info?.app?.commit_date || info?.app?.started_at)}
              </div>
            </div>
          </div>

          {info?.app?.commit_message && (
            <div className="rounded-lg border border-slate-800/70 bg-[#070b12]/70 px-3 py-2 text-xs text-slate-300">
              <span className="text-slate-500 mr-2">Son commit:</span>
              <span>{info.app.commit_message}</span>
            </div>
          )}

          {/* Aksiyon Butonları */}
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <button
              onClick={() => handleCheckUpdates(true)}
              disabled={checking}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50"
            >
              {checking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              <span>GitHub’ı Kontrol Et</span>
            </button>

            {integrations?.coolify_webhook_configured ? (
              !confirmDeploy ? (
                <button
                  onClick={() => setConfirmDeploy(true)}
                  disabled={deploying}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 text-xs font-semibold text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50"
                >
                  {deploying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CloudUpload className="h-3.5 w-3.5" />}
                  <span>VPS’i Güncelle (Coolify)</span>
                </button>
              ) : (
                <div className="inline-flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs">
                  <span className="text-amber-200">Coolify build başlatılsın mı?</span>
                  <button
                    onClick={handleTriggerDeploy}
                    className="rounded bg-emerald-500 px-2.5 py-1 text-[11px] font-semibold text-slate-950 hover:bg-emerald-400"
                  >
                    Evet, Güncelle
                  </button>
                  <button
                    onClick={() => setConfirmDeploy(false)}
                    className="rounded bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:text-white"
                  >
                    İptal
                  </button>
                </div>
              )
            ) : (
              <div className="text-[11px] text-slate-400">
                Tek tık VPS güncelleme için Coolify ortam değişkenlerine{' '}
                <code className="rounded bg-slate-900 px-1.5 py-0.5 text-slate-200">COOLIFY_DEPLOY_WEBHOOK_URL</code>{' '}
                ekleyin.
              </div>
            )}
          </div>

          {waitingNewCommit && (
            <div className="rounded-lg border border-blue-500/30 bg-blue-500/10 px-3 py-2.5 text-xs text-blue-200 flex items-center gap-2">
              <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
              <span>
                Coolify yeni sürümü derleyip devreye alıyor… Yeni sürüm hazır olduğunda burada otomatik bildirilecektir.
              </span>
            </div>
          )}

          {/* GitHub Karşılaştırma Sonucu */}
          {updateCheck && (
            <div className="rounded-lg border border-slate-800 bg-[#070b12] p-3.5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-semibold">
                  {updateCheck.status === 'up_to_date' && (
                    <>
                      <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                      <span className="text-emerald-300">Uygulama Güncel</span>
                    </>
                  )}
                  {updateCheck.status === 'update_available' && (
                    <>
                      <Rocket className="h-4 w-4 text-blue-400" />
                      <span className="text-blue-300">
                        Yeni Sürüm Mevcut ({updateCheck.ahead_by > 0 ? `+${updateCheck.ahead_by} commit` : 'Güncelleme var'})
                      </span>
                    </>
                  )}
                  {updateCheck.status === 'local_ahead' && (
                    <>
                      <GitBranch className="h-4 w-4 text-amber-400" />
                      <span className="text-amber-300">Yerel Sürüm GitHub’dan İleride (Henüz Pushlanmamış)</span>
                    </>
                  )}
                  {(updateCheck.status === 'error' || updateCheck.status === 'not_configured') && (
                    <>
                      <AlertTriangle className="h-4 w-4 text-rose-400" />
                      <span className="text-rose-300">Kontrol Tamamlanamadı</span>
                    </>
                  )}
                  {updateCheck.status === 'unknown_local' && (
                    <>
                      <GitCommit className="h-4 w-4 text-slate-400" />
                      <span className="text-slate-300">GitHub Son Commit Alındı (Yerel Commit Kimliği Yok)</span>
                    </>
                  )}
                </div>
                <span className="text-[11px] text-slate-500">
                  Kontrol: {formatIsoDate(updateCheck.checked_at)} {updateCheck.cached ? '(önbellek)' : ''}
                </span>
              </div>

              {updateCheck.remote_short && (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-300 border-t border-slate-800/80 pt-2.5">
                  <div className="min-w-0">
                    <span className="text-slate-500 mr-1.5">GitHub ({updateCheck.repo}@{updateCheck.branch}):</span>
                    <span className="font-mono text-cyan-300 mr-2">{updateCheck.remote_short}</span>
                    <span className="text-slate-200">{updateCheck.remote_message}</span>
                  </div>
                  {updateCheck.remote_url && (
                    <a
                      href={updateCheck.remote_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-blue-400 hover:text-blue-300 shrink-0"
                    >
                      <span>GitHub</span>
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
              )}

              {updateCheck.commits && updateCheck.commits.length > 0 && (
                <div className="space-y-1.5 border-t border-slate-800/80 pt-2.5">
                  <div className="text-[11px] font-medium text-slate-400">Bekleyen Değişiklikler:</div>
                  <div className="max-h-48 overflow-y-auto space-y-1 pr-1">
                    {updateCheck.commits.map((c) => (
                      <div
                        key={c.sha}
                        className="flex items-start justify-between gap-2 rounded bg-slate-900/70 px-2.5 py-1.5 text-[11px]"
                      >
                        <div className="min-w-0">
                          <span className="font-mono text-blue-300 mr-2">{c.short_sha}</span>
                          <span className="text-slate-200">{c.message}</span>
                        </div>
                        <span className="text-slate-500 shrink-0 font-num">{formatIsoDate(c.date)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {updateCheck.error && (
                <div className="text-xs text-rose-300 border-t border-slate-800/80 pt-2">{updateCheck.error}</div>
              )}
            </div>
          )}

          {deployInfo && (
            <div className="text-[11px] text-slate-400 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/70 pt-2.5">
              <span>
                Son güncelleme tetiklemesi: <strong className="text-slate-200">{formatIsoDate(deployInfo.triggered_at)}</strong>
              </span>
              <span className="font-mono text-emerald-400">HTTP {deployInfo.http_status}</span>
            </div>
          )}
        </section>

        {/* SAĞ: Sistem Sağlığı & Entegrasyon Durumu */}
        <section className="lg:col-span-5 space-y-4">
          {/* VPS & Sistem Sağlığı */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Server className="h-4 w-4 text-emerald-400" />
                <h2 className="text-sm font-semibold text-white">Sistem & Veritabanı Durumu</h2>
              </div>
              {info?.security?.basic_auth_enabled ? (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] text-emerald-300">
                  <ShieldCheck className="h-3 w-3" /> Basic Auth Aktif
                </span>
              ) : (
                <span
                  className="inline-flex items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-300"
                  title="Coolify/Traefik Basic Auth veya Cloudflare Access kullanıyorsanız sorun yoktur."
                >
                  <ShieldAlert className="h-3 w-3" /> Uygulama Parolası Kapalı
                </span>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
                <div className="text-[10px] text-slate-500">Çalışma Süresi (Uptime)</div>
                <div className="mt-0.5 font-semibold text-slate-100 font-num">
                  {formatUptime(info?.app?.uptime_seconds ?? 0)}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
                <div className="text-[10px] text-slate-500">Python / Platform</div>
                <div className="mt-0.5 font-semibold text-slate-100 font-num">
                  Py {info?.app?.python_version || '—'} · {(info?.app?.platform || '—').split(' ')[0]}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
                <div className="text-[10px] text-slate-500">SQLite Boyutu / Şema</div>
                <div className="mt-0.5 font-semibold text-slate-100 font-num">
                  {dbStats?.size_mb ?? 0} MB · Şema v{dbStats?.schema_version ?? 1}
                </div>
              </div>
              <div className="rounded-lg border border-slate-800 bg-[#070b12] p-2.5">
                <div className="text-[10px] text-slate-500">Kayıtlar (İşlem / Backtest)</div>
                <div className="mt-0.5 font-semibold text-slate-100 font-num">
                  {dbStats?.counts?.trades ?? 0} işlem · {dbStats?.counts?.backtest_runs ?? 0} BT
                </div>
              </div>
            </div>

            <div className="rounded-lg border border-slate-800/80 bg-[#070b12] p-2.5 space-y-1 text-[11px] font-mono text-slate-400">
              <div className="flex items-center gap-1.5 text-slate-300 font-sans font-medium mb-1">
                <HardDrive className="h-3.5 w-3.5 text-slate-400" />
                <span>Kalıcı Depolama Yolları</span>
              </div>
              <div className="truncate" title={info?.paths?.sqlite_path}>
                <span className="text-slate-500">DB:</span> {info?.paths?.sqlite_path || '—'}
              </div>
              <div className="truncate" title={info?.paths?.historical_dir}>
                <span className="text-slate-500">Arşiv:</span> {info?.paths?.historical_dir || '—'}
              </div>
              <div className="truncate" title={info?.paths?.custom_strategies_dir}>
                <span className="text-slate-500">Özel Strateji:</span> {info?.paths?.custom_strategies_dir || '—'}
              </div>
            </div>
          </div>

          {/* Coolify & GitHub Entegrasyon Durumu */}
          <div className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-2.5">
            <h2 className="text-sm font-semibold text-white">Ortam Değişkenleri & Entegrasyonlar</h2>
            <p className="text-[11px] text-slate-400">
              Gizli anahtarlar güvenlik nedeniyle yalnızca sunucu ortam değişkenlerinden okunur; tarayıcıya gönderilmez.
            </p>
            <div className="space-y-1.5 text-xs">
              {[
                {
                  key: 'SMC_GITHUB_REPO',
                  ok: Boolean(integrations?.github_configured),
                  detail: integrations?.github_repo || 'Tanımsız',
                },
                {
                  key: 'SMC_GITHUB_TOKEN',
                  ok: Boolean(integrations?.github_token_configured),
                  detail: integrations?.github_token_configured ? 'Bağlı (Private repo hazır)' : 'Yok (Yalnızca public)',
                },
                {
                  key: 'COOLIFY_DEPLOY_WEBHOOK_URL',
                  ok: Boolean(integrations?.coolify_webhook_configured),
                  detail: integrations?.coolify_webhook_configured ? 'Bağlı (Tek tık deploy aktif)' : 'Tanımsız',
                },
                {
                  key: 'SMC_AUTH_USER / PASSWORD',
                  ok: Boolean(info?.security?.basic_auth_enabled),
                  detail: info?.security?.basic_auth_enabled ? 'Aktif' : 'Kapalı (Proxy Auth kullanın)',
                },
              ].map((row) => (
                <div
                  key={row.key}
                  className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-[#070b12] px-3 py-2"
                >
                  <code className="text-[11px] text-slate-300">{row.key}</code>
                  <span
                    className={`text-[11px] font-medium ${
                      row.ok ? 'text-emerald-400' : 'text-slate-500'
                    }`}
                  >
                    {row.detail}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </section>
      </div>

      {/* ALT: Veritabanı & Ayar Yedekleme (VPS <-> PC) */}
      <section className="rounded-xl border border-slate-800/80 bg-[#0d1320] p-4 space-y-3">
        <div className="flex items-center gap-2">
          <Database className="h-4 w-4 text-purple-400" />
          <h2 className="text-sm font-semibold text-white">Veritabanı & Ayar Yedekleme (VPS ↔ PC)</h2>
        </div>
        <p className="text-xs text-slate-400">
          Canlı SQLite veritabanınız Git’ten bağımsız olarak kalıcı diskte saklanır. Yedek almak veya iki ortam arasında
          izleme listesi, strateji varsayılanları ve otopilot ayarlarını taşımak için aşağıdaki araçları kullanabilirsiniz.
        </p>

        <div className="flex flex-wrap items-center gap-2.5 pt-1">
          <a
            href={api.getDbBackupUrl()}
            download
            className="inline-flex items-center gap-1.5 rounded-lg border border-purple-500/40 bg-purple-500/15 px-3.5 py-2 text-xs font-semibold text-purple-200 hover:bg-purple-500/25"
          >
            <Download className="h-3.5 w-3.5" />
            <span>SQLite Yedeği İndir (.db)</span>
          </a>

          <button
            onClick={handleExportSettings}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 hover:text-white"
          >
            <Download className="h-3.5 w-3.5" />
            <span>Ayarları Dışa Aktar (.json)</span>
          </button>

          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={importing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 hover:text-white disabled:opacity-50"
          >
            {importing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
            <span>Ayarları İçe Aktar (.json)</span>
          </button>

          <input
            ref={fileInputRef}
            type="file"
            accept="application/json,.json"
            onChange={handleImportFile}
            className="hidden"
          />
        </div>
      </section>
    </div>
  );
}
