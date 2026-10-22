/** Bulk data pulls (services/api/bulk.py): symbol lists and multi-symbol jobs. Pure helpers for unit testing. */

export type FeedKey = 'history' | 'quotes' | 'fundamentals' | 'events' | 'options_metrics' | 'options_chain' | 'news';
export interface Feed { key: FeedKey; label: string; params: Record<string, 'date' | 'int' | string[]>; max_symbols: number }
export interface BasketRef { key: string; label: string; via?: string }
export interface BasketCatalog { groups: { name: string; baskets: BasketRef[] }[]; custom: BasketRef[] }
export interface Basket { key: string; label: string; group: string; symbols: string[]; weights?: Record<string, number>; as_of: string | null; source: string; unmatched: number; unmatched_examples?: string[] }
export interface SicCode { code: string; office: string; industry: string }
export interface BulkJob {
  id: string; feed: FeedKey; label: string; basket: string | null; status: 'queued' | 'running' | 'succeeded' | 'partial' | 'failed' | 'cancelled';
  created_at: string; finished_at: string | null; done: number; total: number; rows: number; failed?: number; error?: string;
  symbols?: string[]; params?: Record<string, string | number>; results?: Record<string, { ok: boolean; rows: number; error?: string }>;
}

export const FEED_HINTS: Record<FeedKey, string> = {
  history: 'Daily OHLCV with splits and dividends, cached locally so repeat pulls only fetch new sessions.',
  quotes: 'The latest price for each symbol, 12 at a time.',
  fundamentals: 'Income, balance sheet and cash flow line items from SEC XBRL filings, one row per metric and period.',
  events: 'Earnings dates and reported EPS, SEC filings, splits and dividends.',
  options_metrics: 'Implied volatility, skew, term structure, put/call ratios and dealer gamma from the Cboe chain.',
  options_chain: 'Every contract with bid, ask, volume, open interest, IV and greeks from Cboe (delayed).',
  news: 'Headlines and social posts mentioning each symbol, with rule-based sentiment.',
};

const SYMBOL = /^\^?[A-Z0-9][A-Z0-9.\-]{0,19}(=[XF])?$/;

/** Symbols typed or pasted in any mix of commas, spaces, tabs, semicolons and new lines; returns the valid ones (deduplicated) and the rejects. */
export function parseSymbols(text: string): { symbols: string[]; invalid: string[] } {
  const symbols: string[] = [];
  const invalid: string[] = [];
  for (const raw of text.split(/[\s,;|]+/)) {
    const value = raw.trim().replace(/^\$/, '').toUpperCase();
    if (!value) continue;
    if (!SYMBOL.test(value)) invalid.push(raw.trim());
    else if (!symbols.includes(value)) symbols.push(value);
  }
  return { symbols, invalid };
}

/** Adds symbols to a selection without duplicates, keeping the existing order first. */
export function addSymbols(current: string[], more: string[]): string[] {
  const seen = new Set(current);
  return [...current, ...more.filter(symbol => !seen.has(symbol) && seen.add(symbol))];
}

export const jobDone = (job: Pick<BulkJob, 'status'>) => !['queued', 'running'].includes(job.status);

/** "418 of 500 symbols · 12 failed" style progress line. */
export function jobSummary(job: BulkJob): string {
  const failed = job.failed ?? Object.values(job.results ?? {}).filter(result => !result.ok).length;
  const head = jobDone(job) ? `${job.total - failed} of ${job.total} symbols` : `${job.done} of ${job.total} symbols`;
  return `${head} · ${job.rows.toLocaleString('en-US')} rows${failed ? ` · ${failed} failed` : ''}`;
}
