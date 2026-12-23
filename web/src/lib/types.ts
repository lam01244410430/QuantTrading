export type Interval = "1d" | "15m" | "1h" | "4h";
export type MarketInterval = "1m" | "15m" | "1h" | "4h" | "1d" | "1w";
export type RunStatus = "queued" | "running" | "succeeded" | "failed";
export type BacktestSymbol = "SYNTH" | "BTCUSDT" | "ETHUSDT" | "BNBUSDT" | "SOLUSDT" | "XRPUSDT" | "DOGEUSDT" | "ADAUSDT" | "TRXUSDT" | "LINKUSDT" | "AVAXUSDT";
export type BacktestStrategy = "sma_cross" | "rsi_reversion" | "ma_deviation" | "breakout" | "momentum" | "consensus";
export type BacktestStrategyOption = BacktestStrategy | "composite" | "logistic";
export type BacktestCoinSymbol = Exclude<BacktestSymbol, "SYNTH">;

export interface BacktestRequest {
  symbol: BacktestSymbol;
  interval: Interval;
  starting_capital: string;
  position_size: string;
  fee_rate: string;
  slippage_bps?: string;
  strategy?: BacktestStrategy | null;
  params?: Record<string, number> | null;
  composite?: CompositeStrategy | null;
  logistic?: LogisticStrategy | null;
  allocation_pct?: string;
  /** Percent of an entry's budget one average bar move (ATR) may cost; omitted for fixed sizing. */
  risk_pct?: string | null;
  walk_forward?: WalkForwardRequest | null;
  portfolio?: PortfolioRequest | null;
  rotation?: RotationRequest | null;
  /** UTC Unix seconds; `end_time` is exclusive. Both or neither. */
  start_time?: number | null;
  end_time?: number | null;
}

/** Several coins on one capital base; the first symbol is the run's `symbol`. */
export interface PortfolioRequest {
  symbols: string[];
  weighting: "equal" | "inverse_volatility";
  rebalance_bars?: number | null;
}

export interface CompositeComponent {
  feature: StudyFeatureName;
  period: number;
  direction: "high" | "low";
}

export interface CompositeSignalSpec {
  components: CompositeComponent[];
  weights: string[];
  zscore_bars: number;
  entry: string;
  exit: string;
}

export interface CompositeScore {
  components: CompositeComponent[];
  weighting: "equal" | "ic";
  ic_horizon: number;
}

export interface CompositeStrategy {
  score: CompositeScore;
  zscore_bars: number;
  entry: string;
  exit: string;
}

export interface LogisticFeature {
  feature: StudyFeatureName;
  period: number;
}

export interface LogisticStrategy {
  features: LogisticFeature[];
  horizon: number;
  l2: string;
  entry: string;
  exit: string;
}

export interface RotationRequest {
  symbols: BacktestCoinSymbol[];
  feature: StudyFeatureName | "composite";
  period?: number | null;
  direction: "high" | "low";
  top_k: number;
  rebalance_bars: number;
  weighting: "equal" | "inverse_volatility";
  absolute_filter: boolean;
  regime_sma?: number | null;
  composite?: CompositeScore | null;
}

export interface RotationReport {
  feature: StudyFeatureName | "composite";
  period?: number | null;
  direction: "high" | "low";
  top_k: number;
  absolute_filter: boolean;
  regime_sma: number | null;
  decisions?: number | null;
  average_holdings: string;
  cash_rebalances: number;
  held_rebalances: Record<string, number>;
  last_selection: string[];
}

export interface PortfolioReport {
  weighting: "equal" | "inverse_volatility";
  rebalance_bars: number | null;
  rebalances: number;
  symbols: {
    symbol: string;
    fills: number;
    net_pnl: string;
    average_weight_pct: string;
    buy_hold_return_pct: string;
  }[];
  /** Correlation of per-bar close returns, in the order of `symbols`. */
  correlation: (string | null)[][];
}

export interface HistoryCoverage {
  first_time: number;
  last_time: number;
  bars: number;
  missing_bars: number;
}

export interface WalkForwardRequest {
  train_bars: number;
  test_bars: number;
  objective?: "sharpe" | "return";
  grid: Record<string, number[]>;
}

export interface WalkForwardSegment {
  return_pct: string;
  sharpe: string | null;
  max_drawdown_pct: string;
  fills: number;
  fees?: string | null;
  turnover?: string | null;
  turnover_pct?: string | null;
  slippage_cost?: string | null;
  funding_pnl?: string | null;
  cost_pct?: string | null;
}

export interface WalkForwardFold {
  train_start: number;
  test_start: number;
  test_end: number;
  params: Record<string, number>;
  in_sample: WalkForwardSegment;
  out_of_sample: WalkForwardSegment;
}

export interface WalkForwardReport {
  train_bars: number;
  test_bars: number;
  objective: "sharpe" | "return";
  combinations: number;
  folds: WalkForwardFold[];
  in_sample_sharpe: string | null;
  out_of_sample_sharpe: string | null;
  efficiency: string | null;
  profitable_folds: number;
  sharpe_variance?: string | null;
}

export interface CompositeFoldReport {
  test_start: number;
  ics: (string | null)[];
  weights: string[];
}

export interface CompositeReport {
  mode: "cross_section" | "time_series";
  components: CompositeComponent[];
  weighting: "equal" | "ic";
  ic_horizon: number;
  weights: string[];
  folds?: CompositeFoldReport[] | null;
}

export interface LogisticFoldReport {
  test_start: number;
  train_samples: number;
  positive_rate: string | null;
  intercept: string | null;
  coefficients: string[] | null;
  test_samples: number;
  test_accuracy: string | null;
  test_log_loss: string | null;
}

export interface LogisticReport {
  features: LogisticFeature[];
  horizon: number;
  l2: string;
  folds: LogisticFoldReport[];
  test_samples: number;
  test_accuracy: string | null;
  test_log_loss: string | null;
  baseline_log_loss: string | null;
}

export interface BacktestSummary {
  bars: number;
  contract_id: string;
  disclaimer: string;
  fills: number;
  final_equity: string;
  final_position_units: string;
  gross_pnl: string;
  input_file: string;
  input_sha256: string;
  max_drawdown: string;
  max_drawdown_peak_time: number | null;
  max_drawdown_trough_time: number | null;
  net_pnl: string;
  total_fees: string;
}

export interface SimulatedFill {
  id: number;
  signal_time: number;
  fill_time: number;
  side: "BUY" | "SELL";
  units: string;
  price: string;
  notional: string;
  fee: string;
  cash_after: string;
  /** Portfolio runs only. */
  symbol?: string | null;
  kind?: "signal" | "rebalance" | null;
}

export interface EquityPoint {
  time: number;
  cash: string;
  position_units: string;
  close: string;
  equity: string;
  peak: string;
  drawdown: string;
}

export interface BacktestResult {
  summary: BacktestSummary;
  equity_curve: EquityPoint[];
  fills: SimulatedFill[];
  metrics?: BacktestMetrics | null;
  walk_forward?: WalkForwardReport | null;
  history?: HistoryCoverage | null;
  robustness?: Robustness | null;
  portfolio?: PortfolioReport | null;
  rotation?: RotationReport | null;
  composite?: CompositeReport | null;
  logistic?: LogisticReport | null;
}

/** Resampling statistics of a coin run; intervals are 5th to 95th percentile. */
export interface Robustness {
  samples: number;
  sharpe_low: string;
  sharpe_high: string;
  sharpe_p_value: string;
  return_low_pct: string;
  return_high_pct: string;
  trades: number;
  drawdown_median_pct: string | null;
  drawdown_p95_pct: string | null;
  trials: number;
  deflated_sharpe: string | null;
}

export interface BacktestMetrics {
  return_pct: string | null;
  max_drawdown_pct: string | null;
  sharpe: string | null;
  sortino?: string | null;
  round_trips: number;
  win_rate: string | null;
  exposure_pct: string | null;
  buy_hold_return_pct: string | null;
}

export interface BacktestRun {
  id: string;
  status: RunStatus;
  created_at: string;
  request: BacktestRequest;
}

export interface BacktestDetail extends BacktestRun {
  result: BacktestResult | null;
  error: string | null;
}

export type StudyFeatureName =
  | "momentum"
  | "volatility"
  | "vol_adj_momentum"
  | "ma_gap"
  | "rsi"
  | "range_position"
  | "volume_ratio"
  | "atr_share"
  | "taker_buy_ratio"
  | "funding_rate";

export interface StudyFeature {
  name: StudyFeatureName;
  period: number;
}

export interface StudyRequest {
  symbols: string[];
  interval: Interval;
  start_time?: number;
  end_time?: number;
  features: StudyFeature[];
  horizons: number[];
  split_pct: number;
}

export interface StudySegment {
  ic: string | null;
  t_stat: string | null;
  p_value: string | null;
  hit_rate: string | null;
  spread_pct: string | null;
  samples: number;
}

export interface StudyRow {
  feature: StudyFeatureName;
  period: number;
  horizon: number;
  mode: "time_series" | "cross_section";
  in_sample: StudySegment;
  out_of_sample: StudySegment;
  q_value: string | null;
  verdict: "confirmed" | "in_sample_only" | "none";
}

export interface StudyReport {
  bars: number;
  symbols: number;
  split_time: number;
  history: HistoryCoverage;
  tests: number;
  rows: StudyRow[];
}

export interface StudyRun {
  id: string;
  status: RunStatus;
  created_at: string;
  request: StudyRequest;
}

export interface StudyList {
  studies: StudyRun[];
}

export interface StudyDetail extends StudyRun {
  result: StudyReport | null;
  error: string | null;
}

export interface Candle {
  time: number;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
}

export interface CandleList {
  symbol: string;
  interval: MarketInterval;
  candles: Candle[];
}

export interface KnowledgeCitation {
  n: number;
  source_id: string;
  url: string;
  title: string | null;
  snippet: string;
}

export interface KnowledgeAnswer {
  answer: string;
  citations: KnowledgeCitation[];
  model: string;
}

export interface KnowledgeSource {
  id: string;
  url: string;
  title: string | null;
  status: "pending" | "ingesting" | "ready" | "failed";
  error: string | null;
  chunks_count: number;
  last_crawled_at: string | null;
  created_at: string;
}

export interface KnowledgeStatus {
  firecrawl_configured: boolean;
  vertex_configured: boolean;
  sources_ready: number;
  chunks: number;
}

export interface KnowledgeQuery {
  id: string;
  question: string;
  answer: string;
  citations: KnowledgeCitation[];
  model: string;
  created_at: string;
}

export interface MarketQuote {
  symbol: string;
  base_asset: string;
  quote_asset: string;
  last_price: string | null;
  change_24h_pct: string | null;
  last_time: number | null;
}

export interface MarketDepth {
  symbol: string;
  last_update_id: number;
  bids: [string, string][];
  asks: [string, string][];
}

export interface MarketTrade {
  id: number;
  price: string;
  qty: string;
  time: number;
  side: PaperSide;
}

export interface MarketTrades {
  symbol: string;
  trades: MarketTrade[];
}

export interface MarketTicker {
  symbol: string;
  last_price: string;
  price_change: string;
  price_change_pct: string;
  high: string;
  low: string;
  volume: string;
  quote_volume: string;
}

export type PaperSide = "BUY" | "SELL";
export type PaperOrderType = "MARKET" | "LIMIT" | "STOP_LIMIT";
export type PaperOrderStatus = "open" | "partially_filled" | "filled" | "cancelled";

export interface PaperOrderRequest {
  symbol: string;
  side: PaperSide;
  type: PaperOrderType;
  quantity: string;
  limit_price?: string;
  stop_price?: string;
}

export interface PaperBalance {
  asset: string;
  free: string;
  locked: string;
}

export interface PaperAccount {
  balances: PaperBalance[];
  equity_usdt: string;
  starting_usdt: string;
  pnl_usdt: string;
}

export interface PaperRiskStatus {
  max_order_notional_usdt: string;
  max_position_pct: string;
  daily_loss_limit_usdt: string;
  max_hedge_margin_pct: string;
  hedge_margin_usdt: string | null;
  hedge_margin_pct: string | null;
  halted: boolean;
  halted_at: string | null;
  day_start_equity_usdt: string;
  equity_usdt: string;
  daily_pnl_usdt: string;
  daily_loss_remaining_usdt: string;
}

export interface PaperRiskSettingsUpdate {
  max_order_notional_usdt: string;
  max_position_pct: string;
  daily_loss_limit_usdt: string;
  max_hedge_margin_pct: string;
}

export interface ExecutionCostRow {
  symbol: string | null;
  interval: string | null;
  fills: number;
  slippage_bps_mean: string | null;
  slippage_bps_median: string | null;
  slippage_bps_p10: string | null;
  slippage_bps_p90: string | null;
  slippage_bps_stderr: string | null;
  fee_rate_mean: string | null;
  delay_seconds_median: string | null;
}

export interface ExecutionCostBot {
  bot_id: string;
  name: string | null;
  fills: number;
  measured_fills: number;
  hedge_actions: number;
  turnover_usdt: string;
  fees_usdt: string;
  slippage_usdt: string;
  funding_usdt: string;
  net_cost_usdt: string;
}

export interface PaperBotCapital {
  bot_id: string;
  name: string;
  status: string;
  capital_usdt: string;
  cash_usdt: string;
  holdings_usdt: string;
  hedge_unrealized_usdt: string;
  equity_usdt: string;
  pnl_usdt: string;
  return_pct: string;
  fees_usdt: string;
  fills: number;
  capital_exceeded: boolean;
  hedge_journal_gap: boolean;
  unmarked_symbols: string[];
}

export interface PaperBotCapitalReport {
  bots: PaperBotCapital[];
  allocated_capital_usdt: string;
  account_equity_usdt: string;
  account_pnl_usdt: string;
  bots_pnl_usdt: string;
  unattributed_pnl_usdt: string;
}

export interface ExecutionCosts {
  lookback_days: number;
  min_fills: number;
  configured_maker_fee_rate: string;
  configured_taker_fee_rate: string;
  configured_slippage_bps: string;
  configured_depth_participation: string;
  overall: ExecutionCostRow;
  rows: ExecutionCostRow[];
  excluded_no_reference: number;
  suggested_fee_rate: string | null;
  suggested_slippage_bps: string | null;
  bots?: ExecutionCostBot[];
}

export type PaperBotInterval = "1m" | "15m" | "1h" | "4h" | "1d";
export type PaperBotStrategy = BacktestStrategy | "composite" | "rotation";
export interface PaperBotRequest {
  name: string;
  symbol: string;
  interval: PaperBotInterval;
  strategy: PaperBotStrategy;
  params?: Record<string, number>;
  order_notional_usdt: string;
  venue?: "paper" | "exchange" | "live";
  risk_pct?: string;
  research_run_id?: string;
  password?: string;
}
export interface BotResearch {
  run_id: string;
  verdict: "good" | "weak" | "bad";
  approved: boolean;
  approval_reason: string | null;
  out_of_sample_sharpe: string | null;
  efficiency: string | null;
  profitable_folds: number;
  folds: number;
}
export interface PaperBot {
  id: string;
  name: string;
  symbol: string;
  interval: PaperBotInterval;
  strategy: PaperBotStrategy;
  params: Record<string, number>;
  signal_spec: CompositeSignalSpec | null;
  state: Record<string, unknown>;
  order_notional_usdt: string;
  status: "running" | "stopped";
  position_qty: string;
  venue: "paper" | "exchange" | "live";
  risk_pct?: string | null;
  research?: BotResearch | null;
  last_candle_open_ts: string | null;
  created_at: string;
  orders_count: number;
}
export interface PaperBotEvent {
  id: string;
  bot_id: string;
  candle_open_ts: string;
  action: "BUY" | "SELL" | "REJECTED";
  order_id: string | null;
  detail: string | null;
  created_at: string;
}
export type BotMonitorStatus = "ok" | "decay" | "insufficient_data" | "no_research" | "unsupported";
export interface BotMonitorDifference {
  time: number;
  expected: "BUY" | "SELL" | null;
  actual: "BUY" | "SELL" | null;
  symbol: string | null;
  leg: "spot" | "hedge" | null;
}
export interface BotMonitor {
  status: BotMonitorStatus;
  reasons: ("sharpe" | "ic")[];
  live_start: number | null;
  live_bars: number | null;
  gap: boolean | null;
  live_return_pct: string | null;
  live_sharpe: string | null;
  research_sharpe: string | null;
  sharpe_z: string | null;
  live_fills: number | null;
  live_ic: string | null;
  research_ic: string | null;
  ic_z: string | null;
  ic_pairs: number | null;
  ic_horizon: number | null;
  decisions_matched: number | null;
  decisions_missed: number | null;
  decisions_extra: number | null;
  hedge_actions: number | null;
  risk_exits: number | null;
  differences: BotMonitorDifference[];
}

export interface PaperTradeOrder {
  id: string;
  symbol: string;
  side: PaperSide;
  type: PaperOrderType;
  quantity: string;
  limit_price: string | null;
  stop_price: string | null;
  triggered_at: string | null;
  reserved: string;
  status: PaperOrderStatus;
  created_at: string;
  updated_at: string;
  filled_quantity?: string;
  fill_price: string | null;
  fee: string | null;
  filled_at: string | null;
  bot_id?: string | null;
}

export interface ContractIssue {
  code: string;
  row: number;
  column: string;
  message: string;
}

export interface AuthUser {
  username: string;
  role: "admin";
}

export interface LagPercentiles {
  p50: number | null;
  p95: number | null;
  p99: number | null;
  samples: number;
}

export interface StreamDeadLetter {
  consumer_group: string;
  message_id: string;
  event_id: string | null;
  error_code: string;
  deliveries: number;
  recorded_at: string;
}

export interface StreamHealth {
  stream: string;
  collector: {
    connected: boolean;
    alive: boolean;
    heartbeat_age_seconds: number | null;
    last_message_age_seconds: number | null;
    reconnects: number;
    bars_repaired: number;
  };
  series: {
    live: number;
    backfilling: number;
    gap: number;
    stale: number;
    not_live: { symbol: string; timeframe: string; status: "backfilling" | "gap" | "stale" }[];
  };
  lag_seconds: { close_to_persisted: LagPercentiles; relay: LagPercentiles; consumer: LagPercentiles };
  outbox: { unpublished: number; oldest_unpublished_age_seconds: number | null };
  redis: {
    entries: number;
    over_max_entries: boolean;
    groups: { name: string; pending: number; lag: number | null }[];
  };
  dead_letters: number;
  recent_dead_letters: StreamDeadLetter[];
}

export interface OpsCheck {
  key: string;
  kind: "telemetry" | "data" | "process" | "decisions";
  severity: "warning" | "critical";
  detail: Record<string, unknown>;
}

export interface OpsAlert extends OpsCheck {
  status: "open" | "resolved";
  opened_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  reopen_count: number;
}

export interface OpsAlertReport {
  checked_at: string;
  checks: OpsCheck[];
  alerts: OpsAlert[];
}

export type LiveOrderType = "MARKET" | "LIMIT";
export type LiveOrderStatus =
  | "pending_submit" | "new" | "partially_filled" | "filled"
  | "cancelled" | "rejected" | "expired" | "unknown";

export interface LiveOrderRequest {
  symbol: string;
  side: PaperSide;
  type: LiveOrderType;
  quantity: string;
  limit_price?: string;
  client_request_id?: string;
}

export interface LiveOrder {
  id: string;
  mode: "paper" | "testnet" | "live";
  client_order_id: string;
  exchange_order_id: number | null;
  symbol: string;
  side: PaperSide;
  type: LiveOrderType;
  quantity: string;
  limit_price: string | null;
  status: LiveOrderStatus;
  filled_quantity: string;
  quote_quantity: string;
  reject_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface LiveAccount {
  mode: "paper" | "testnet" | "live";
  balances: PaperBalance[];
  equity_usdt: string;
}

export interface LiveRiskSettingsUpdate {
  live_enabled: boolean;
  max_order_notional_usdt: string;
  max_position_notional_usdt: string;
  max_total_exposure_usdt: string;
  max_open_orders: number;
  daily_loss_limit_usdt: string;
  password?: string;
}

export interface LiveRiskStatus extends Omit<LiveRiskSettingsUpdate, "password"> {
  halted: boolean;
  halted_at: string | null;
  halt_reason: string | null;
}

export interface TradingControls {
  global_halt: boolean;
  exchange_halt: boolean;
  reason: string | null;
  set_by: string | null;
  set_at: string | null;
}

export interface LiveCredentialsUpdate {
  api_key: string;
  api_secret: string;
  password: string;
}

export interface LiveStatus {
  mode: "paper" | "testnet" | "live";
  sandbox: "testnet" | "demo" | "mainnet";
  credentials_configured: boolean;
  credentials_source: "user" | "shared" | null;
  credentials_key_hint: string | null;
  credentials_storage: boolean;
  controls: TradingControls;
  risk: LiveRiskStatus;
  open_breaks: number;
  reconciled_at: string | null;
}

export interface ReconciliationBreak {
  id: string;
  kind: string;
  ref: string;
  detail: Record<string, unknown>;
  created_at: string;
  resolved_at: string | null;
}
