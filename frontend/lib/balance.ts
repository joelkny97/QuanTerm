/** Personal balance sheet payloads (see services/api/balance.py) and how ratios read. Pure functions for unit testing. */

export type ItemKind = 'asset' | 'liability';
export type Valuation = 'manual' | 'holding' | 'paper_book';

export interface BalanceItem {
  id: string; kind: ItemKind; category: string; name: string; institution: string | null; valuation: Valuation; value: string | null; symbol: string | null;
  quantity: string | null; cost_basis: string | null; book_id: string | null; interest_rate: string | null; monthly_payment: string | null; liquid: boolean;
  notes: string | null; updated_at: string; current_value: string; value_source: 'manual' | 'market' | 'last_entered' | 'paper_book'; value_as_of: string | null;
  price?: string; unrealized_gain?: string; book_name?: string;
}
export interface Ratios {
  debt_to_assets: number | null; net_worth_to_assets: number | null; liquidity_ratio: number | null; emergency_fund_months: number | null;
  debt_to_income: number | null; savings_rate: number | null; invested_share: number | null; weighted_apr: number | null;
}
export interface BalanceSheet {
  id: string; name: string; currency: string; monthly_income: string | null; monthly_expenses: string | null; created_at: string; updated_at: string; as_of: string;
  items: BalanceItem[]; ratios: Ratios; notes: string[];
  totals: { assets: string; liabilities: string; net_worth: string; liquid_assets: string; short_term_liabilities: string; invested_assets: string; monthly_debt_payments: string; annual_interest: string };
  by_category: { asset: Record<string, string>; liability: Record<string, string> };
  allocation: { category: string; label: string; value: string; share: number | null }[];
}
export interface SheetSummary { id: string; name: string; currency: string; updated_at: string; net_worth: string; items: number }
export interface Snapshot { date: string; net_worth: string; assets: string; liabilities: string; liquid_assets: string; invested_assets: string }
export interface Catalog { assets: { key: string; label: string; liquid: boolean }[]; liabilities: { key: string; label: string; short_term: boolean }[]; currencies: string[] }

/** Whole-unit currency: $1,234,567 (negative as −$1,234). */
export function currency(value: string | number | null | undefined, code = 'USD'): string {
  const number = Number(value);
  if (value === null || value === undefined || value === '' || !Number.isFinite(number)) return '—';
  const text = Math.abs(number).toLocaleString('en-US', { style: 'currency', currency: code, maximumFractionDigits: 0 });
  return number < 0 ? `−${text}` : text;
}

type Tone = '' | 'positive' | 'negative';
export interface RatioView { key: keyof Ratios; label: string; value: string; tone: Tone; hint: string }

/** Each ratio with a reading and a rule-of-thumb hint. Tones flag common thresholds; they are not advice. */
export function ratioViews(ratios: Ratios): RatioView[] {
  const pct = (value: number | null, digits = 0) => value === null ? '—' : `${(value * 100).toFixed(digits)}%`;
  const band = (value: number | null, good: (v: number) => boolean, bad: (v: number) => boolean): Tone => value === null ? '' : good(value) ? 'positive' : bad(value) ? 'negative' : '';
  return [
    { key: 'emergency_fund_months', label: 'Emergency fund', value: ratios.emergency_fund_months === null ? '—' : `${ratios.emergency_fund_months} months`,
      tone: band(ratios.emergency_fund_months, v => v >= 6, v => v < 3), hint: 'Liquid assets ÷ monthly expenses; 3–6 months is a common target' },
    { key: 'debt_to_assets', label: 'Debt to assets', value: pct(ratios.debt_to_assets), tone: band(ratios.debt_to_assets, v => v < 0.3, v => v > 0.6),
      hint: 'Liabilities ÷ assets' },
    { key: 'debt_to_income', label: 'Debt to income', value: pct(ratios.debt_to_income), tone: band(ratios.debt_to_income, v => v <= 0.28, v => v > 0.43),
      hint: 'Monthly debt payments ÷ monthly income; lenders often look for under 36–43%' },
    { key: 'savings_rate', label: 'Savings rate', value: pct(ratios.savings_rate), tone: band(ratios.savings_rate, v => v >= 0.2, v => v < 0), hint: '(Income − expenses) ÷ income' },
    { key: 'liquidity_ratio', label: 'Liquidity ratio', value: ratios.liquidity_ratio === null ? '—' : `${ratios.liquidity_ratio}×`,
      tone: band(ratios.liquidity_ratio, v => v >= 2, v => v < 1), hint: 'Liquid assets ÷ short-term debt (cards, personal loans, taxes due)' },
    { key: 'invested_share', label: 'Invested', value: pct(ratios.invested_share), tone: '', hint: 'Investments, retirement, crypto and business ÷ assets' },
    { key: 'weighted_apr', label: 'Average APR', value: ratios.weighted_apr === null ? '—' : `${ratios.weighted_apr.toFixed(2)}%`,
      tone: band(ratios.weighted_apr, v => v < 5, v => v > 15), hint: 'Balance-weighted interest rate on debts with a rate' },
  ];
}

/** Items of one kind grouped by category in catalog order, each with its subtotal. */
export function grouped(sheet: BalanceSheet, kind: ItemKind, labels: Record<string, string>): { category: string; label: string; total: string; items: BalanceItem[] }[] {
  const totals = sheet.by_category[kind];
  return Object.keys(totals).map(category => ({ category, label: labels[category] ?? category, total: totals[category],
    items: sheet.items.filter(item => item.kind === kind && item.category === category).sort((a, b) => Number(b.current_value) - Number(a.current_value)) }));
}

export const SOURCE_LABELS: Record<BalanceItem['value_source'], string> = { manual: 'entered', market: 'market', last_entered: 'stale', paper_book: 'paper book' };
