export type MarketRow = Record<string, string | number | null>;

/** Provider entry from GET v1/sources. */
export interface DataSource {
  id: string;
  label: string;
  provider: string;
  kind: string;
  configured: boolean;
  reason?: string | null;
}

export interface ResearchConfig {
  symbol: string;
  strategy: "moving_average" | "buy_and_hold" | "donchian" | "bollinger" | "rsi";
  lookback: number;
  bollinger_entry: number;
  bollinger_exit: number;
  rsi_entry: number;
  rsi_exit: number;
  fast: number;
  slow: number;
  initial_cash: number;
  commission_bps: number;
  slippage_bps: number;
  max_weight: number;
  periods_per_year: number;
  risk_free_per_period: number;
  exchange_timezone: string;
  /** Price basis: total-return (splits + dividends back-adjusted), split-adjusted, or as traded with accounting. */
  adjustment: PriceAdjustment;
  allow_short: boolean;
  /** Annual borrow cost on short market value, in basis points. */
  borrow_bps: number;
}

export type PriceAdjustment = "total_return" | "split" | "raw";

export const PRICE_ADJUSTMENTS: { id: PriceAdjustment; label: string; detail: string }[] = [
  { id: "total_return", label: "Total return", detail: "Splits and dividends back-adjusted; dividends reinvested." },
  { id: "split", label: "Split-adjusted", detail: "Price return only; dividends ignored." },
  { id: "raw", label: "As traded", detail: "Real prices; splits rescale shares and dividends are paid in cash." },
];

export interface Job {
  id: string;
  symbol: string;
  strategy: string;
  kind?: "research" | "paper" | "research_eval" | "research_stats" | "ml_train" | "forecast" | "research_custom";
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress?: number;
  stage?: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
}

export interface Metrics {
  total_return: number;
  max_drawdown: number;
  annualized_volatility: number | null;
  sharpe: number | null;
  fees_paid: number;
  turnover: number;
  dividends_received?: number;
  borrow_paid?: number;
  short_exposure?: number;
  ignored_shorts?: number;
}

export interface Snapshot {
  timestamp: string;
  cash: number;
  quantity: number;
  mark: number;
  equity: number;
  cost_basis: number;
  realized_pnl: number;
  unrealized_pnl: number;
  fees_paid: number;
  dividends?: number;
  borrow_paid?: number;
}

export interface Fill {
  symbol: string;
  timestamp: string;
  decision_time: string;
  quantity: number;
  requested_quantity: number;
  price: number;
  fee: number;
  /** Book quantity right after the fill (negative = short). */
  position_after?: number;
}

/** Strategy exposure ("greeks" of a stock strategy): net/gross exposure, dollar delta and beta. */
export interface ExposureProfile {
  reference: string; average_net: number | null; average_gross: number | null; max_gross: number | null; current_net: number | null;
  time_long: number | null; time_short: number | null; dollar_delta: number; beta: number | null; beta_adjusted_delta: number | null;
  dollar_delta_by_name?: Record<string, number>;
}

export interface SignalAnalysis {
  horizons: number[];
  events: { time: string; from: number; to: number; kind: string; price: number; forward: Record<string, number | null> }[];
  summary: ({ kind: string; count: number; baseline: Record<string, number | null> } & Record<string, unknown>)[];
  baseline: Record<string, number | null>;
}

export interface Report {
  manifest: {
    config: ResearchConfig;
    source: string;
    input_sha256: string;
    bar_count: number;
    assumptions: string[];
    adjustment?: PriceAdjustment;
    corporate_actions?: CorporateAction[];
    strategy_definition?: Record<string, unknown>;
    evaluation?: "batch" | "per_bar";
  };
  metrics: Metrics;
  benchmark_metrics: Metrics;
  snapshots: Snapshot[];
  fills: Fill[];
  signal_analysis?: SignalAnalysis;
  exposure?: ExposureProfile;
  curves: {
    timestamps: string[];
    equity: number[];
    benchmark_equity: number[];
    drawdown: number[];
    benchmark_drawdown: number[];
  };
}

export interface CorporateAction {
  session: string;
  dividend?: number;
  split_ratio?: number;
  dividend_source?: string;
}

export interface QualityIssue {
  code: string;
  severity: "error" | "warning";
  message: string;
  count: number;
  sessions: string[];
}

export interface DataQuality {
  passed: boolean;
  issues: QualityIssue[];
  stats: {
    rows: number;
    first: string | null;
    last: string | null;
    basis?: string;
    dividends?: number;
    splits?: number;
    reconciliation?: { checked: number; max_error: number | null; session: string | null } | null;
  };
}

export interface CorporateActionSummary {
  basis?: string | null;
  actions: CorporateAction[];
  dividends?: number;
  splits?: number;
  dividends_inferred?: boolean;
  error?: string;
}
