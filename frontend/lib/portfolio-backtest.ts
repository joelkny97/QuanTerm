/** Portfolio backtest request and report types (see quanterm/portfolio/backtest.py). */
import type { ExposureProfile } from './types.ts';

export interface PortfolioCatalog {
  builtins: { kind: string; label: string; params: Record<string, number | boolean> }[];
  modules: { key: string; name: string; description: string; allow_short?: boolean; params: { name: string; kind: string; default: unknown }[] }[];
  rebalance: string[];
  max_universe: number;
}

export interface PortfolioMetrics { total_return: number; sharpe: number | null; max_drawdown: number; annualized_volatility: number | null; turnover?: number; fees_paid?: number; borrow_paid?: number; rebalances?: number; average_names?: number }

export interface PortfolioReport {
  kind: 'portfolio';
  manifest: { request: Record<string, unknown>; strategy_label: string; benchmark: string; sessions: number; assumptions: string[]; data: { symbol: string; source: string; bars: number }[] };
  metrics: PortfolioMetrics;
  benchmark_metrics: PortfolioMetrics;
  curves: { timestamps: string[]; equity: number[]; benchmark_equity: (number | null)[]; drawdown: number[] };
  holdings: { timestamp: string; weights: Record<string, number>; cash: number }[];
  fills: { timestamp: string; symbol: string; quantity: number; price: number; fee: number; position_after: number }[];
  fill_count: number;
  contributions: { symbol: string; pnl: number }[];
  latest_weights: Record<string, number>;
  exposure?: ExposureProfile;
}

/** "AAPL, msft  NVDA\nKO" → ["AAPL", "MSFT", "NVDA", "KO"] (unique, in order). */
export function parseUniverse(text: string): string[] {
  return [...new Set(text.split(/[\s,;]+/).map(value => value.trim().toUpperCase()).filter(Boolean))];
}
