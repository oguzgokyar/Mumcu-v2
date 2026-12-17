export type Direction = 'BUY' | 'SELL' | 'NONE';

export interface BarData {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  is_open?: boolean;
}

export interface LiveTick {
  symbol: string;
  bid: number;
  ask: number;
  mid: number;
  window_high?: number;
  window_low?: number;
  spread_pips: number;
  direction: number;
  source: string;
  timestamp: string;
  epoch: number;
}

export interface InstrumentItem {
  symbol: string;
  name: string;
  asset_class: 'forex' | 'commodity' | 'index' | 'stock' | 'csv';
  provider: string;
  digits: number;
  pip_size: number;
  contract_size: number;
  in_watchlist?: boolean;
  price?: number | null;
  bid?: number | null;
  ask?: number | null;
  spread_pips?: number;
  price_source?: string | null;
}

export interface StrategyField {
  name: string;
  title: string;
  description: string;
  type: string;
  enum?: string[] | null;
  minimum?: number | null;
  maximum?: number | null;
  default: unknown;
}

export interface StrategyRiskConfig {
  sl_mode: 'strategy' | 'atr' | 'pips' | 'pct';
  sl_value: number | null;
  tp_mode: 'rr' | 'atr' | 'pips' | 'pct';
  tp_value: number | null;
}

export interface StrategyMeta {
  id: string;
  name: string;
  description: string;
  category: string;
  is_builtin?: boolean;
  file_name?: string;
  factory_timeframe?: string;
  recommended_timeframe?: string;
  default_timeframe?: string;
  recommended_timeframes?: string[];
  required_indicators: string[];
  defaults: Record<string, unknown>;
  current_params: Record<string, unknown>;
  risk_config?: StrategyRiskConfig;
  fields: StrategyField[];
  enabled: boolean;
  autopilot_enabled?: boolean;
  has_custom_defaults?: boolean;
}

export interface GlobalSettings {
  scan_timeframe_mode: 'strategy_recommended' | 'fixed';
  scan_timeframe: string;
  scan_interval_sec: number;
  initial_balance: number;
  risk_pct: number;
  tp_r_multiple: number;
  commission_bps: number;
  max_open_positions: number;
  daily_drawdown_limit_pct: number;
  min_signal_score: number;
  include_open_stop_risk: boolean;
  use_dynamic_spread: boolean;
  killzone_only: boolean;
  shields: ShieldConfig;
}

export type OverlayLayerKey =
  | 'fvg'
  | 'ob'
  | 'bos'
  | 'liquidity'
  | 'swings'
  | 'indicators'
  | 'markers';

export interface OverlayLayerMeta {
  key: OverlayLayerKey;
  label: string;
  default_visible: boolean;
  color: string;
  count: number;
}

export interface OverlayMarker {
  time: number;
  position: 'aboveBar' | 'belowBar' | 'inBar';
  shape: 'arrowUp' | 'arrowDown' | 'circle' | 'square';
  color: string;
  text: string;
}

export interface SmcOverlays {
  strategy_id?: string | null;
  layers_meta?: OverlayLayerMeta[];
  suppress_setup_zone_box?: boolean;
  fvgs: Array<{
    start_time: number;
    end_time: number;
    top: number;
    bottom: number;
    direction: 'bullish' | 'bearish';
    mitigated: boolean;
    label: string;
    role?: 'primary' | 'context';
    fill_color?: string;
    border_color?: string;
    line_style?: 'solid' | 'dashed' | 'dotted';
    line_width?: number;
  }>;
  obs: Array<{
    start_time: number;
    end_time: number;
    top: number;
    bottom: number;
    direction: 'bullish' | 'bearish';
    mitigated: boolean;
    strength?: number;
    label: string;
    role?: 'primary' | 'context';
    fill_color?: string;
    border_color?: string;
    line_style?: 'solid' | 'dashed' | 'dotted';
    line_width?: number;
  }>;
  bos_choch: Array<{
    kind: 'bos' | 'choch';
    start_time: number;
    end_time: number;
    price: number;
    direction: 'bullish' | 'bearish';
    label: string;
    role?: 'primary' | 'context';
    color?: string;
    line_style?: 'solid' | 'dashed' | 'dotted';
    line_width?: number;
  }>;
  swings: Array<{
    time: number;
    price: number;
    direction: 'high' | 'low';
    label: string;
    color?: string;
  }>;
  liquidity: Array<{
    start_time: number;
    end_time: number;
    price: number;
    direction: 'bullish' | 'bearish' | 'neutral';
    swept: boolean;
    label: string;
    role?: 'primary' | 'context';
    color?: string;
    line_style?: 'solid' | 'dashed' | 'dotted';
    line_width?: number;
  }>;
  indicator_lines?: Array<{
    id: string;
    label: string;
    color: string;
    lineWidth?: number;
    points: Array<{ time: number; value: number }>;
  }>;
  markers?: OverlayMarker[];
}

export interface StrategyDecisionView {
  strategy_id: string;
  strategy_name: string;
  symbol: string;
  timeframe: string;
  setup: Direction;
  score: number;
  stage_code: string;
  reason: string;
  entry_price?: number | null;
  stop_loss?: number | null;
  take_profit_1?: number | null;
  take_profit_2?: number | null;
  atr14?: number | null;
  bar_time?: string | null;
  zone_top?: number | null;
  zone_bottom?: number | null;
  score_breakdown: Record<string, number>;
  checklist: Array<{ step: string; ok: boolean; detail: string }>;
}

export interface TradeItem {
  id: number;
  signal_uid: string;
  symbol: string;
  strategy_id: string;
  strategy_name: string;
  timeframe: string;
  direction: Direction;
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  lot_size: number;
  status: 'OPEN' | 'CLOSED';
  entry_time: string;
  exit_price?: number | null;
  exit_time?: string | null;
  pnl?: number | null;
  exit_reason?: string | null;
  current_price?: number | null;
  unrealized_pnl?: number | null;
  sl_risk_usd?: number | null;
  tp_val_usd?: number | null;
  r_multiple?: number | null;
  planned_rr?: number | null;
  risk_pips?: number | null;
  duration_min?: number | null;
  exit_reason_label?: string | null;
  signal_score?: number | null;
  entry_reason?: string | null;
}

export interface SignalItem {
  id: number;
  signal_uid: string;
  symbol: string;
  strategy_id: string;
  strategy_name: string;
  timeframe: string;
  direction: Direction;
  entry_price: number;
  stop_loss: number;
  take_profit_1: number;
  take_profit_2: number;
  score: number;
  reason: string;
  status: 'ACTIVE' | 'EXECUTED' | 'EXPIRED' | 'CANCELLED';
  created_at: string;
  closed_at?: string | null;
  expires_at?: string | null;
  invalidation_reason?: string | null;
  invalidation_label?: string | null;
  zone_key?: string | null;
  checklist?: Array<{ step: string; ok: boolean; detail: string }>;
  linked_trade_id?: number | null;
}

export interface MarketContextView {
  session: { code: string; label: string; killzone: boolean; liquidity: string };
  prev_day_hl?: {
    prev_day: string;
    pdh: number;
    pdl: number;
    pdh_broken: boolean;
    pdl_broken: boolean;
    position_vs_range: string;
  } | null;
  smt?: {
    pair: string;
    dxy_price: number;
    dxy_change_pct: number;
    signal: 'BULLISH_SMT' | 'BEARISH_SMT' | 'ALIGNED';
    summary: string;
  } | null;
  news_blackout: { active: boolean; reason: string | null };
  upcoming_news: Array<{
    title: string;
    country: string;
    currency: string;
    date: string;
    minutes_to_event: number;
  }>;
  estimated_spread_pips: number;
  data_health: {
    price_source: string;
    bars_source: string;
    price_basis?: string;
    volume_coverage_pct: number;
    news_ready: boolean;
    dxy_connected: boolean;
  };
}

export interface LiveViewResponse {
  symbol: string;
  spec: InstrumentItem;
  timeframe: string;
  source: string;
  tick: LiveTick | null;
  bars: BarData[];
  overlays: SmcOverlays;
  selected_strategy_id: string | null;
  decision: StrategyDecisionView | null;
  all_decisions: StrategyDecisionView[];
  open_positions: TradeItem[];
  active_signals: SignalItem[];
  market_context?: MarketContextView;
  timestamp: string;
}

export interface ScannerCell {
  strategy_id: string;
  strategy_name: string;
  timeframe?: string;
  setup: Direction;
  score: number;
  stage_code: string;
  reason: string;
  entry_price?: number | null;
  stop_loss?: number | null;
  take_profit_1?: number | null;
}

export interface ScannerRow {
  symbol: string;
  name: string;
  asset_class: string;
  provider: string;
  digits: number;
  price: number | null;
  bid: number | null;
  ask: number | null;
  spread_pips: number;
  price_source: string;
  change_pct: number;
  bars_count: number;
  best_score: number;
  has_signal: boolean;
  cells: Record<string, ScannerCell>;
}

export interface ScannerSnapshot {
  updated_at: string | null;
  timeframe: string;
  strategies: Array<{ id: string; name: string; category: string; timeframe?: string }>;
  rows: ScannerRow[];
  signals_count: number;
}

export interface ShieldConfig {
  calendar_guard_enabled: boolean;
  block_holidays?: boolean;
  block_weekly_open?: boolean;
  news_guard_enabled: boolean;
  news_before_min: number;
  news_after_min: number;
  reentry_cooldown_min: number;
  max_feed_drift_atr: number;
  max_signal_drift_r?: number;
  cap_at_next_h1_close?: boolean;
  zone_reuse_ttl_hours: number;
}

export interface OperationsSummary {
  autopilot_enabled: boolean;
  initial_balance: number;
  balance: number;
  equity: number;
  realized_pnl_total: number;
  floating_pnl: number;
  open_stop_risk: number;
  today_realized_pnl: number;
  daily_net: number;
  daily_loss_limit: number;
  daily_circuit_breaker_active: boolean;
  open_positions_count: number;
  max_open_positions: number;
  active_signals_count: number;
  closed_trades_count: number;
  win_rate_pct: number;
  risk_pct: number;
  tp_r_multiple: number;
  scan_timeframe_mode?: 'strategy_recommended' | 'fixed';
  scan_timeframe: string;
  scan_interval_sec?: number;
  enabled_strategies: string[];
  shields: ShieldConfig;
  timestamp: string;
}

export interface AuditEvent {
  id: number;
  ts: string;
  category: string;
  event_type: string;
  severity: string;
  symbol?: string | null;
  strategy_id?: string | null;
  signal_uid?: string | null;
  trade_id?: number | null;
  summary: string;
}

export interface BacktestMetrics {
  initial_balance: number;
  final_balance: number;
  gross_pnl?: number;
  total_fees?: number;
  net_pnl: number;
  net_return_pct: number;
  total_trades: number;
  win_count: number;
  loss_count: number;
  win_rate_pct: number;
  avg_win_usd?: number;
  avg_loss_usd?: number;
  avg_win_r?: number;
  avg_loss_r?: number;
  payoff_ratio?: number;
  profit_factor: number;
  max_drawdown_usd: number;
  max_drawdown_pct: number;
  avg_r: number;
  expectancy_usd: number;
  sharpe_ratio: number;
}

export interface BacktestTagDef {
  run_id: string;
  name: string;
  color: string;
  created_at?: string;
}

export interface BacktestTrade {
  id: number;
  trade_uid?: string;
  strategy_id: string;
  strategy_name: string;
  symbol: string;
  timeframe?: string;
  direction: 'BUY' | 'SELL';
  entry_time: number;
  exit_time: number;
  hold_bars?: number;
  entry_price: number;
  exit_price: number;
  stop_loss: number;
  take_profit: number;
  lot_size: number;
  gross_pnl?: number;
  fee?: number;
  pnl: number;
  r_multiple: number;
  mfe_r?: number;
  mae_r?: number;
  exit_reason: string;
  reason: string;
  tags?: string[];
  note?: string;
}

export type AiDossierAnalysisMode =
  | 'backtest_trade'
  | 'live_position'
  | 'closed_trade'
  | 'active_signal'
  | 'historical_signal';

export interface AiDossierResponse {
  source_type?: 'backtest' | 'signals';
  analysis_mode?: AiDossierAnalysisMode;
  is_live?: boolean;
  resolved_kind?: SignalInspectKind;
  run_id?: string;
  strategy_id: string;
  trade_id?: number;
  signal_uid?: string;
  ai_prompt: string;
  dossier: {
    trade_uid: string;
    run_id?: string;
    source_type?: 'backtest' | 'signals';
    analysis_mode?: AiDossierAnalysisMode;
    lifecycle_status?: string;
    lifecycle_badge?: string;
    lifecycle_label?: string;
    is_live?: boolean;
    symbol: string;
    timeframe: string;
    strategy_id: string;
    strategy_name: string;
    sl_tp_policy: string;
    strategy_params: Record<string, unknown>;
    session?: {
      code: string;
      label: string;
      killzone: boolean;
      liquidity: string;
    };
    trade: BacktestTrade & {
      signal_uid?: string;
      entry_time_utc?: string;
      exit_time_utc?: string | null;
      expires_at_utc?: string | null;
      duration_hours?: number;
      planned_rr?: number;
      risk_pips?: number;
      current_price?: number | null;
      unrealized_pnl?: number | null;
      sl_risk_usd?: number | null;
      take_profit_2?: number | null;
      distance_to_entry_pips?: number | null;
      status?: string;
      score?: number | null;
      exit_reason_label?: string | null;
      invalidation_reason?: string | null;
      invalidation_label?: string | null;
      linked_trade_id?: number | null;
      linked_trade_summary?: string | null;
    };
    anatomy: {
      decision_stage?: string | null;
      decision_score?: number | null;
      decision_reason?: string | null;
      checklist: Array<{ step: string; ok: boolean; detail: string }>;
      primary_fvgs: Array<Record<string, unknown>>;
      primary_obs: Array<Record<string, unknown>>;
      primary_bos_choch: Array<Record<string, unknown>>;
      primary_liquidity: Array<Record<string, unknown>>;
    };
    tags: string[];
    note: string;
    audit_timeline?: AuditEvent[];
    ohlcv_window: Array<{
      time_utc: string;
      o: number;
      h: number;
      l: number;
      c: number;
      v: number;
    }>;
  };
}

export type TradeDossierResponse = AiDossierResponse;

export interface BacktestYearlyRow {
  year: number;
  trades: number;
  wins: number;
  win_rate_pct: number;
  net_pnl: number;
  return_pct: number;
  profit_factor: number;
  avg_r: number;
}

export interface NewsCalendarStatus {
  ready: boolean;
  source: string;
  events_count: number;
  start_date: string | null;
  end_date: string | null;
  coverage_years: number;
}

export interface BacktestSymbolBreakdown {
  symbol: string;
  bars_count: number;
  coverage_years: number;
  warning?: string | null;
  metrics: BacktestMetrics;
  shield_stats?: {
    blocked_by_news: number;
    blocked_by_calendar: number;
    blocked_by_session: number;
    avg_spread_pips: number;
  };
  yearly_breakdown?: BacktestYearlyRow[];
  equity_curve: Array<{ time: number; equity: number; drawdown_pct: number }>;
}

export interface BacktestStrategyResult {
  strategy_id: string;
  strategy_name: string;
  timeframe?: string;
  bars_count?: number;
  warmup_bars?: number;
  coverage_years?: number;
  start_time?: string | null;
  end_time?: string | null;
  warning?: string | null;
  params: Record<string, unknown>;
  risk_config?: StrategyRiskConfig;
  sl_tp_label?: string;
  overlays?: SmcOverlays;
  metrics: BacktestMetrics;
  shield_stats?: {
    blocked_by_news: number;
    blocked_by_calendar: number;
    blocked_by_session: number;
    avg_spread_pips: number;
  };
  yearly_breakdown?: BacktestYearlyRow[];
  equity_curve: Array<{ time: number; equity: number; drawdown_pct: number }>;
  trades: BacktestTrade[];
  symbol_breakdown?: BacktestSymbolBreakdown[];
}

export interface BacktestTimeframeChart {
  timeframe: string;
  bars_count: number;
  total_bars_with_warmup?: number;
  warmup_bars?: number;
  coverage_years: number;
  start_time: string;
  end_time: string;
  bars: BarData[];
  overlays: SmcOverlays;
}

export interface HistoricalArchiveStatus {
  symbol: string;
  asset_class: string;
  source: string;
  supported_4y: boolean;
  ready: boolean;
  files_count: number;
  bars_m1: number;
  size_mb: number;
  start_date: string | null;
  end_date: string | null;
  coverage_years: number;
  syncing: boolean;
}

export interface BacktestRunResult {
  run_id: string;
  symbol: string;
  primary_symbol?: string;
  symbols?: string[];
  is_multi_symbol?: boolean;
  timeframe: string;
  primary_timeframe?: string;
  timeframe_mode?: 'strategy_default' | 'fixed';
  timeframes_used?: string[];
  timeframe_note?: string | null;
  source: string;
  bars_count: number;
  coverage_years?: number;
  start_time: string;
  end_time: string;
  bars: BarData[];
  overlays: SmcOverlays;
  timeframe_charts?: Record<string, BacktestTimeframeChart>;
  comparison: Array<
    BacktestMetrics & {
      strategy_id: string;
      strategy_name: string;
      timeframe?: string;
      sl_tp_label?: string;
      bars_count?: number;
      warning?: string | null;
    }
  >;
  results: BacktestStrategyResult[];
  run_tags?: BacktestTagDef[];
  data_health?: {
    volume_coverage_pct: number;
    volume_source: string;
    price_basis?: string;
    candle_align?: string;
    stitch_gap_days?: number;
    gap_warning?: string | null;
    spread_mode: string;
    news_calendar_status: NewsCalendarStatus;
    news_shield_active: boolean;
    killzone_only: boolean;
  };
}

export interface GitHubCommitSummary {
  sha: string;
  short_sha: string;
  message: string;
  author?: string | null;
  date?: string | null;
  url?: string | null;
}

export interface UpdateCheckResponse {
  status: 'up_to_date' | 'update_available' | 'local_ahead' | 'unknown_local' | 'not_configured' | 'error';
  checked_at: string;
  cached: boolean;
  repo?: string | null;
  branch: string;
  local_commit?: string | null;
  local_short?: string | null;
  remote_commit?: string | null;
  remote_short?: string | null;
  remote_message?: string | null;
  remote_author?: string | null;
  remote_date?: string | null;
  remote_url?: string | null;
  update_available: boolean;
  ahead_by: number;
  commits: GitHubCommitSummary[];
  can_trigger_deploy: boolean;
  error?: string | null;
}

export interface DeployTriggerResponse {
  ok: boolean;
  triggered_at: string;
  previous_commit?: string | null;
  previous_short?: string | null;
  http_status: number;
  message: string;
}

export interface SystemInfoResponse {
  app: {
    version: string;
    commit?: string | null;
    short_commit?: string | null;
    branch: string;
    build_time?: string | null;
    commit_date?: string | null;
    commit_message?: string | null;
    runtime_env: 'docker' | 'local' | string;
    started_at: string;
    uptime_seconds: number;
    python_version: string;
    platform: string;
  };
  database: {
    path: string;
    size_bytes: number;
    size_mb: number;
    schema_version: number;
    counts: Record<string, number>;
  };
  paths: {
    sqlite_path: string;
    historical_dir: string;
    custom_strategies_dir: string;
    backups_dir: string;
  };
  security: {
    basic_auth_enabled: boolean;
  };
  integrations: {
    github_repo?: string | null;
    github_branch: string;
    github_configured: boolean;
    github_token_configured: boolean;
    coolify_webhook_configured: boolean;
    coolify_api_token_configured: boolean;
  };
  feed?: {
    biquote_ws_connected?: boolean;
    fresh_ticks?: number;
  };
  ws_clients?: number;
  strategies_count?: number;
  watchlist_count?: number;
  last_update_check?: UpdateCheckResponse | null;
  last_deploy_trigger?: DeployTriggerResponse | null;
}

export interface SettingsExportBundle {
  format: string;
  exported_at: string;
  schema_version: number;
  settings: Record<string, unknown>;
}

export type SignalInspectKind = 'position' | 'trade' | 'signal';

export interface SignalsFeedResponse {
  trades: TradeItem[];
  signals: SignalItem[];
}

export interface SignalsCockpitResponse {
  resolved_kind: SignalInspectKind;
  lifecycle_note?: string | null;
  symbol: string;
  spec: InstrumentItem;
  timeframe: string;
  own_strategy_id: string;
  own_strategy_name: string;
  own_timeframe: string;
  selected_strategy_id: string | null;
  source: string;
  price_basis?: string;
  is_live: boolean;
  tick: LiveTick | null;
  bars: BarData[];
  overlays: SmcOverlays;
  decision: StrategyDecisionView | null;
  all_decisions: StrategyDecisionView[];
  trade: TradeItem | null;
  signal: SignalItem | null;
  chart_trade: BacktestTrade | null;
  open_positions: TradeItem[];
  audit_timeline: AuditEvent[];
  timestamp: string;
}

export interface StrategyNote {
  id: string;
  title: string;
  content: string;
  file_name: string;
  relative_path: string;
  category: string;
  tags: string[];
  pinned: boolean;
  created_at: string;
  updated_at: string;
  preview: string;
}

export interface NoteCategoryInfo {
  name: string;
  slug: string;
  count: number;
  is_default: boolean;
}

export interface NoteTagInfo {
  name: string;
  count: number;
}

export interface NotesListResponse {
  notes: StrategyNote[];
  count: number;
  categories: NoteCategoryInfo[];
  tags: NoteTagInfo[];
  notes_dir: string;
}

export interface NoteMutationResponse extends NotesListResponse {
  note: StrategyNote;
}

export interface NoteDeleteResponse extends NotesListResponse {
  ok: boolean;
  deleted: StrategyNote;
}

export interface NoteCategoryCreateResponse {
  category: NoteCategoryInfo;
  categories: NoteCategoryInfo[];
}

export interface NoteCategoryDeleteResponse extends NotesListResponse {
  ok: boolean;
  deleted: string;
  slug: string;
  moved_notes: number;
}
