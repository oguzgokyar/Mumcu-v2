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

export interface SmcOverlays {
  fvgs: Array<{
    start_time: number;
    end_time: number;
    top: number;
    bottom: number;
    direction: 'bullish' | 'bearish';
    mitigated: boolean;
    label: string;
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
  }>;
  bos_choch: Array<{
    kind: 'bos' | 'choch';
    start_time: number;
    end_time: number;
    price: number;
    direction: 'bullish' | 'bearish';
    label: string;
  }>;
  swings: Array<{
    time: number;
    price: number;
    direction: 'high' | 'low';
    label: string;
  }>;
  liquidity: Array<{
    start_time: number;
    end_time: number;
    price: number;
    direction: 'bullish' | 'bearish';
    swept: boolean;
    label: string;
  }>;
  indicator_lines?: Array<{
    id: string;
    label: string;
    color: string;
    lineWidth?: number;
    points: Array<{ time: number; value: number }>;
  }>;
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
  expires_at?: string | null;
  invalidation_reason?: string | null;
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
  news_guard_enabled: boolean;
  news_before_min: number;
  news_after_min: number;
  reentry_cooldown_min: number;
  max_feed_drift_atr: number;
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

export interface BacktestTrade {
  id: number;
  strategy_id: string;
  strategy_name: string;
  symbol: string;
  direction: 'BUY' | 'SELL';
  entry_time: number;
  exit_time: number;
  entry_price: number;
  exit_price: number;
  stop_loss: number;
  take_profit: number;
  lot_size: number;
  pnl: number;
  r_multiple: number;
  exit_reason: string;
  reason: string;
}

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
      bars_count?: number;
      warning?: string | null;
    }
  >;
  results: BacktestStrategyResult[];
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
