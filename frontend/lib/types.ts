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
}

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
}

export interface Fill {
  symbol: string;
  timestamp: string;
  decision_time: string;
  quantity: number;
  requested_quantity: number;
  price: number;
  fee: number;
}

export interface Report {
  manifest: {
    config: ResearchConfig;
    source: string;
    input_sha256: string;
    bar_count: number;
    assumptions: string[];
  };
  metrics: Metrics;
  benchmark_metrics: Metrics;
  snapshots: Snapshot[];
  fills: Fill[];
  curves: {
    timestamps: string[];
    equity: number[];
    benchmark_equity: number[];
    drawdown: number[];
    benchmark_drawdown: number[];
  };
}
