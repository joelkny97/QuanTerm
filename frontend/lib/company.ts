/** Company fundamentals and corporate-events payloads (see services/api/fundamentals.py). */

export interface MetricInfo { key: string; label: string; unit: string; kind: 'flow' | 'stock'; statement: string }

export interface Statements {
  symbol: string;
  name: string;
  source: 'sec' | 'yahoo';
  cik: number | null;
  currency: string;
  period: 'Q' | 'FY';
  ends: string[];
  labels: string[];
  filed: (string | null)[];
  metrics: Record<string, (number | null)[]>;
  derived: Record<string, boolean[]>;
  catalog: MetricInfo[];
  notes: string[];
}

export interface DailyFundamentals {
  symbol: string;
  source: string;
  currency_mismatch: boolean;
  dates: string[];
  close: (number | null)[];
  series: Record<string, (number | null)[]>;
  ratios: Record<string, string>;
}

export interface CompanyEvent {
  symbol: string;
  type: string;
  label: string;
  timestamp: string;
  session: string;
  timing: 'before_open' | 'market_hours' | 'after_close';
  form: string | null;
  url: string | null;
  source: 'sec' | 'prices';
  eps_reported?: number;
  eps_derived?: boolean;
  eps_estimate?: number | null;
  surprise_pct?: number | null;
  revenue_reported?: number | null;
  fiscal_period_end?: string;
  dividend?: number;
  split_ratio?: number;
}

export interface EventsResult {
  symbol: string;
  name: string;
  profile: { sicDescription?: string; exchanges?: string[]; fiscalYearEnd?: string };
  events: CompanyEvent[];
  count: number;
  upcoming: { date: string; eps_estimate: number | null } | null;
  notes: string[];
}

export interface Study {
  offsets: number[];
  count: number;
  abnormal: boolean;
  mean_car?: number[];
  median_car?: number[];
  day0_mean?: number;
  day0_abs_mean?: number;
  day0_t?: number | null;
  post_drift?: number;
  positive_share?: number;
}

export const EVENT_GROUPS: { id: string; label: string; types: string[] | null }[] = [
  { id: 'all', label: 'All events (except insider trades)', types: null },
  { id: 'earnings', label: 'Earnings releases', types: ['earnings'] },
  { id: 'material', label: 'Material 8-K events', types: ['acquisition', 'material_agreement', 'management_change', 'restructuring', 'impairment', 'restatement', 'bankruptcy', 'financing', 'equity_issuance', 'control_change', 'auditor_change', 'cybersecurity', 'listing', 'other'] },
  { id: 'actions', label: 'Dividends & splits', types: ['dividend', 'split'] },
  { id: 'filings', label: 'Periodic filings', types: ['quarterly_report', 'annual_report', 'foreign_report', 'proxy'] },
  { id: 'insider', label: 'Insider transactions', types: ['insider_trade'] },
];

export const TIMING: Record<CompanyEvent['timing'], string> = { before_open: 'Before open', market_hours: 'Market hours', after_close: 'After close' };

/** 1.2e11 → "120.00B"; per-share values keep two decimals. */
export function compact(value: number | null | undefined, unit = ''): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  if (unit.endsWith('/shares')) return value.toFixed(2);
  for (const [size, suffix] of [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'K']] as const) {
    if (Math.abs(value) >= size) return `${(value / size).toFixed(2)}${suffix}`;
  }
  return value.toLocaleString('en-US', { maximumFractionDigits: 2 });
}
