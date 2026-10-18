import type { CorporateActionSummary, DataQuality, MarketRow } from './types';

export const DATASET_KEY = 'quanterm.backtest-dataset';
export const EXPORT_FORMATS = ['csv', 'json', 'jsonl', 'parquet', 'sqlite'] as const;
export interface Dataset {
  id?: string;
  source?: string;
  symbol: string;
  provider: string;
  interval: string;
  start: string;
  end: string;
  fetched_at: string;
  rows: MarketRow[];
  bar_count: number;
  excluded_incomplete: number;
  latest?: { row: MarketRow; complete: boolean };
  backtest_ready: boolean;
  validation_error: string | null;
  assumptions: string[];
  quality?: DataQuality;
  corporate_actions?: CorporateActionSummary;
  cached?: boolean;
  stale?: boolean;
  dropped_sessions?: string[];
}

/** Larger datasets are handed to the backtest lab by saved ID instead of inline rows. */
export const INLINE_ROW_LIMIT = 2000;
