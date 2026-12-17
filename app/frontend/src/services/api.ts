import type {
  AiDossierResponse,
  AuditEvent,
  BacktestRunResult,
  BacktestTagDef,
  BarData,
  DeployTriggerResponse,
  GlobalSettings,
  HistoricalArchiveStatus,
  InstrumentItem,
  LiveViewResponse,
  NewsCalendarStatus,
  NoteCategoryCreateResponse,
  NoteCategoryDeleteResponse,
  NoteDeleteResponse,
  NoteMutationResponse,
  NotesListResponse,
  OperationsSummary,
  ScannerSnapshot,
  SettingsExportBundle,
  ShieldConfig,
  SignalInspectKind,
  SignalItem,
  SignalsCockpitResponse,
  SignalsFeedResponse,
  SmcOverlays,
  StrategyMeta,
  StrategyRiskConfig,
  SystemInfoResponse,
  TradeDossierResponse,
  TradeItem,
  UpdateCheckResponse,
} from '../types';

const BASE = '/api/v1';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.detail || err.message || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<{ status: string; feed: { biquote_ws_connected: boolean; fresh_ticks: number } }>('/health'),

  getWatchlist: () => request<{ symbols: string[]; items: InstrumentItem[] }>('/watchlist'),
  getCatalog: () => request<{ instruments: InstrumentItem[] }>('/instruments/catalog'),
  addWatchlist: (symbol: string) =>
    request<{ symbols: string[]; added: string }>('/watchlist/add', {
      method: 'POST',
      body: JSON.stringify({ symbol }),
    }),
  removeWatchlist: (symbol: string) =>
    request<{ symbols: string[]; removed: string }>(`/watchlist/${encodeURIComponent(symbol)}`, {
      method: 'DELETE',
    }),

  getLiveView: (
    params: { symbol: string; timeframe: string; strategy_id?: string; limit?: number; fresh?: boolean },
    signal?: AbortSignal
  ) => {
    const q = new URLSearchParams({
      symbol: params.symbol,
      timeframe: params.timeframe,
      limit: String(params.limit ?? 240),
    });
    if (params.strategy_id) q.set('strategy_id', params.strategy_id);
    if (params.fresh) q.set('fresh', 'true');
    return request<LiveViewResponse>(`/market/live-view?${q.toString()}`, { signal });
  },

  getStrategies: (includeDisabled = true) =>
    request<{ strategies: StrategyMeta[]; global_settings?: GlobalSettings }>(
      `/strategies?include_disabled=${includeDisabled}`
    ),
  getStrategyTemplates: () =>
    request<{ templates: Array<{ id: string; name: string; description: string; code: string }> }>(
      '/strategies/templates'
    ),
  getStrategySource: (strategyId: string) =>
    request<{ strategy_id: string; file_name: string; is_builtin: boolean; code: string }>(
      `/strategies/${encodeURIComponent(strategyId)}/source`
    ),
  validateCustomStrategy: (code: string, overwrite_id?: string | null) =>
    request<{
      ok: boolean;
      metadata: StrategyMeta;
      dry_run: { stage_code: string; setup: string; score: number; reason: string };
    }>('/strategies/validate', {
      method: 'POST',
      body: JSON.stringify({ code, overwrite_id: overwrite_id || undefined }),
    }),
  saveCustomStrategy: (code: string, overwrite_id?: string | null) =>
    request<{ ok: boolean; strategy_id: string; file_name: string; strategy: StrategyMeta; strategies: StrategyMeta[] }>(
      '/strategies/custom',
      {
        method: 'POST',
        body: JSON.stringify({ code, overwrite_id: overwrite_id || undefined }),
      }
    ),
  deleteCustomStrategy: (strategyId: string) =>
    request<{ ok: boolean; deleted: string; strategies: StrategyMeta[] }>(
      `/strategies/custom/${encodeURIComponent(strategyId)}`,
      { method: 'DELETE' }
    ),
  updateStrategySettings: (
    strategyId: string,
    payload: {
      enabled?: boolean;
      autopilot_enabled?: boolean;
      default_timeframe?: string;
      params?: Record<string, unknown>;
      risk_config?: StrategyRiskConfig;
    }
  ) =>
    request<{ strategy: StrategyMeta }>(`/strategies/${encodeURIComponent(strategyId)}/settings`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  resetStrategyDefaults: (strategyId: string) =>
    request<{ strategy: StrategyMeta }>(
      `/strategies/${encodeURIComponent(strategyId)}/reset-defaults`,
      { method: 'POST' }
    ),
  reloadStrategies: () =>
    request<{ reloaded: string[]; count: number; strategies: StrategyMeta[] }>('/strategies/reload', {
      method: 'POST',
    }),
  updateStrategyParams: (strategyId: string, params: Record<string, unknown>) =>
    request<{ strategy_id: string; params: Record<string, unknown> }>(
      `/strategies/${encodeURIComponent(strategyId)}/params`,
      { method: 'PUT', body: JSON.stringify(params) }
    ),

  getGlobalSettings: () =>
    request<{ settings: GlobalSettings; summary: OperationsSummary }>('/settings/global'),
  updateGlobalSettings: (settings: GlobalSettings) =>
    request<{ settings: GlobalSettings; summary: OperationsSummary }>('/settings/global', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }),

  getScannerMatrix: (timeframe: string, refresh = false) =>
    request<ScannerSnapshot>(`/scanner/matrix?timeframe=${encodeURIComponent(timeframe)}&refresh=${refresh}`),
  scanNow: (payload: { symbols?: string[]; strategy_ids?: string[]; timeframe: string }) =>
    request<ScannerSnapshot>('/scanner/scan', { method: 'POST', body: JSON.stringify(payload) }),

  getSummary: () => request<OperationsSummary>('/autopilot/summary'),
  toggleAutopilot: (enabled: boolean) =>
    request<OperationsSummary>('/autopilot/toggle', { method: 'POST', body: JSON.stringify({ enabled }) }),
  updateAutopilotConfig: (cfg: Record<string, unknown>) =>
    request<{ summary: OperationsSummary }>('/autopilot/config', { method: 'PUT', body: JSON.stringify(cfg) }),
  updateShields: (cfg: ShieldConfig) =>
    request<{ shields: ShieldConfig }>('/autopilot/shields', { method: 'PUT', body: JSON.stringify(cfg) }),
  autopilotScanNow: () => request<Record<string, unknown>>('/autopilot/scan-now', { method: 'POST' }),
  overrideCircuit: () => request<OperationsSummary>('/autopilot/circuit-override', { method: 'POST' }),
  resetWallet: (initial_balance?: number) =>
    request<OperationsSummary>('/autopilot/wallet/reset', {
      method: 'POST',
      body: JSON.stringify({ initial_balance }),
    }),
  panicClose: () => request<{ ok: boolean; closed_count: number }>('/autopilot/panic-close', { method: 'POST' }),

  getPositions: () => request<{ positions: TradeItem[] }>('/positions'),
  closePosition: (tradeId: number) =>
    request<{ ok: boolean; trade: TradeItem }>(`/positions/${tradeId}/close`, { method: 'POST' }),
  getTrades: (status?: string) =>
    request<{ trades: TradeItem[] }>(`/trades${status ? `?status=${status}` : ''}`),
  getSignals: (status?: string) =>
    request<{ signals: SignalItem[] }>(`/signals${status ? `?status=${status}` : ''}`),
  getSignalsFeed: (limit = 120) =>
    request<SignalsFeedResponse>(`/signals/feed?limit=${limit}`),
  getSignalsCockpit: (
    params: {
      kind: SignalInspectKind;
      ref: string;
      strategy_id?: string;
      timeframe?: string;
    },
    signal?: AbortSignal
  ) => {
    const q = new URLSearchParams({
      kind: params.kind,
      ref: params.ref,
    });
    if (params.strategy_id) q.set('strategy_id', params.strategy_id);
    if (params.timeframe) q.set('timeframe', params.timeframe);
    return request<SignalsCockpitResponse>(`/signals/cockpit?${q.toString()}`, { signal });
  },
  getSignalDossier: (params: {
    kind: SignalInspectKind;
    ref: string;
    barsBefore?: number;
    barsAfter?: number;
  }) => {
    const q = new URLSearchParams({
      kind: params.kind,
      ref: params.ref,
      bars_before: String(params.barsBefore ?? 25),
      bars_after: String(params.barsAfter ?? 15),
    });
    return request<AiDossierResponse>(`/signals/dossier?${q.toString()}`);
  },
  executeSignal: (signalId: number, force = false) =>
    request<{ ok: boolean; trade: TradeItem }>(`/signals/${signalId}/execute?force=${force}`, {
      method: 'POST',
    }),
  dismissSignal: (signalId: number) =>
    request<{ signal: SignalItem }>(`/signals/${signalId}/dismiss`, { method: 'POST' }),
  getAudit: (limit = 60, symbol?: string) =>
    request<{ events: AuditEvent[]; last_traces: Array<Record<string, unknown>> }>(
      `/audit?limit=${limit}${symbol ? `&symbol=${encodeURIComponent(symbol)}` : ''}`
    ),

  listCsvFiles: () => request<{ files: Array<{ name: string; path: string }> }>('/backtest/csv-files'),
  uploadCsv: async (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`${BASE}/backtest/upload-csv`, { method: 'POST', body: fd });
    if (!res.ok) throw new Error('CSV yüklenemedi');
    return (await res.json()) as { ok: boolean; name: string; size: number };
  },
  runBacktest: (payload: Record<string, unknown>) =>
    request<BacktestRunResult>('/backtest/run', { method: 'POST', body: JSON.stringify(payload) }),
  listBacktestRuns: () =>
    request<{
      runs: Array<{
        id: string;
        created_at: string;
        symbol: string;
        timeframe: string;
        source: string;
        strategies: string[];
        summary?: {
          coverage_years?: number;
          timeframes_used?: string[];
          symbols?: string[];
          comparison?: Array<{
            strategy_id: string;
            strategy_name: string;
            net_pnl: number;
            net_return_pct: number;
            total_trades: number;
            win_rate_pct: number;
          }>;
        };
      }>;
    }>('/backtest/runs'),
  getBacktestRun: (runId: string) => request<BacktestRunResult>(`/backtest/runs/${encodeURIComponent(runId)}`),

  getHistoricalStatus: (symbol?: string) =>
    request<{ items: HistoricalArchiveStatus[] }>(
      `/historical/status${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`
    ),
  syncHistorical: (symbol: string, years = 4, force = false) =>
    request<{ status: HistoricalArchiveStatus }>('/historical/sync', {
      method: 'POST',
      body: JSON.stringify({ symbol, years, force }),
    }),
  getBacktestBarsWindow: (
    symbol: string,
    timeframe: string,
    centerTime: number,
    options?:
      | string
      | {
          candleAlign?: string;
          strategyId?: string;
          runId?: string;
          entryTime?: number;
          exitTime?: number;
        }
  ) => {
    const q = new URLSearchParams({
      symbol,
      timeframe,
      center_time: String(centerTime),
    });
    if (typeof options === 'string') {
      q.set('candle_align', options);
    } else if (options) {
      if (options.candleAlign) q.set('candle_align', options.candleAlign);
      if (options.strategyId) q.set('strategy_id', options.strategyId);
      if (options.runId) q.set('run_id', options.runId);
      if (options.entryTime != null) q.set('entry_time', String(options.entryTime));
      if (options.exitTime != null) q.set('exit_time', String(options.exitTime));
    }
    return request<{
      symbol: string;
      timeframe: string;
      strategy_id?: string | null;
      bars: BarData[];
      overlays: SmcOverlays;
    }>(`/backtest/bars-window?${q.toString()}`);
  },
  listBacktestTags: (runId: string) =>
    request<{ run_id: string; tags: BacktestTagDef[] }>(
      `/backtest/runs/${encodeURIComponent(runId)}/tags`
    ),
  createBacktestTag: (runId: string, name: string, color = 'blue') =>
    request<{ run_id: string; tags: BacktestTagDef[] }>(
      `/backtest/runs/${encodeURIComponent(runId)}/tags`,
      { method: 'POST', body: JSON.stringify({ name, color }) }
    ),
  deleteBacktestTag: (runId: string, tagName: string) =>
    request<{ run_id: string; tags: BacktestTagDef[] }>(
      `/backtest/runs/${encodeURIComponent(runId)}/tags/${encodeURIComponent(tagName)}`,
      { method: 'DELETE' }
    ),
  updateTradeAnnotation: (
    tradeUid: string,
    body: {
      run_id: string;
      strategy_id: string;
      trade_id: number;
      tags: string[];
      note: string;
    }
  ) =>
    request<{
      trade_uid: string;
      tags: string[];
      note: string;
      run_tags: BacktestTagDef[];
    }>(`/backtest/trades/${encodeURIComponent(tradeUid)}/annotation`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  getTradeDossier: (tradeUid: string, barsBefore = 25, barsAfter = 10) =>
    request<AiDossierResponse>(
      `/backtest/trades/${encodeURIComponent(tradeUid)}/dossier?bars_before=${barsBefore}&bars_after=${barsAfter}`
    ),
  getNewsStatus: () => request<{ status: NewsCalendarStatus }>('/historical/news-status'),
  syncHistoricalNews: (years = 4) =>
    request<{ status: NewsCalendarStatus }>(`/historical/sync-news?years=${years}`, { method: 'POST' }),
  syncMissingData: (payload: {
    symbol?: string | null;
    years?: number;
    include_archive?: boolean;
    include_calendar?: boolean;
    background?: boolean;
  }) =>
    request<Record<string, unknown>>('/data/sync-missing', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Sistem, GitHub sürüm kontrolü, Coolify güncelleme & yedekleme
  getSystemInfo: () => request<SystemInfoResponse>('/system/info'),
  checkSystemUpdates: (force = false) =>
    request<UpdateCheckResponse>(`/system/updates/check?force=${force ? 'true' : 'false'}`),
  triggerSystemDeploy: () =>
    request<DeployTriggerResponse>('/system/updates/deploy', { method: 'POST' }),
  getDbBackupUrl: () => `${BASE}/system/backup/db`,
  exportSystemSettings: () => request<SettingsExportBundle>('/system/settings/export'),
  importSystemSettings: (payload: Record<string, unknown>) =>
    request<{ ok: boolean; updated_keys: string[]; ignored_keys: string[] }>('/system/settings/import', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Strateji Notları (notlar/*.md — özel kategoriler ve etiketleme)
  getNotes: (params?: {
    category?: string;
    tags?: string[];
    q?: string;
    pinned_only?: boolean;
    sort_by?: 'updated_at' | 'created_at' | 'title';
  }) => {
    const q = new URLSearchParams();
    if (params?.category && params.category !== 'ALL') q.set('category', params.category);
    if (params?.tags?.length) {
      for (const t of params.tags) q.append('tag', t);
    }
    if (params?.q) q.set('q', params.q);
    if (params?.pinned_only) q.set('pinned_only', 'true');
    if (params?.sort_by) q.set('sort_by', params.sort_by);
    const qs = q.toString();
    return request<NotesListResponse>(`/notes${qs ? `?${qs}` : ''}`);
  },
  createNote: (payload: {
    title: string;
    content: string;
    category?: string;
    tags?: string[];
    pinned?: boolean;
  }) =>
    request<NoteMutationResponse>('/notes', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateNote: (
    noteId: string,
    payload: {
      title: string;
      content: string;
      category?: string;
      tags?: string[];
      pinned?: boolean;
    }
  ) =>
    request<NoteMutationResponse>(`/notes/${encodeURIComponent(noteId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteNote: (noteId: string) =>
    request<NoteDeleteResponse>(`/notes/${encodeURIComponent(noteId)}`, { method: 'DELETE' }),
  createNoteCategory: (name: string) =>
    request<NoteCategoryCreateResponse>('/notes/categories', {
      method: 'POST',
      body: JSON.stringify({ name }),
    }),
  deleteNoteCategory: (name: string) =>
    request<NoteCategoryDeleteResponse>(`/notes/categories/${encodeURIComponent(name)}`, {
      method: 'DELETE',
    }),
};
