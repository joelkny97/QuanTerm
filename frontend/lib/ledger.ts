/** Ledger microservice payloads (see services/ledger) and helpers. Pure functions for unit testing. */

export interface Proposal {
  id: string; key: string; kind: 'item' | 'sheet'; status: 'pending' | 'applied' | 'dismissed' | 'superseded'; title: string; detail: string;
  confidence: 'high' | 'medium' | 'low'; needs: string[]; update?: boolean; filename: string; document_id: string | null; created_at: string;
  payload: Record<string, string | null>; item_id?: string;
}
export interface LedgerDocument {
  id: string; filename: string; uploaded_at: string; errors: string[];
  parts: { source: string; kind: 'transactions' | 'holdings' | 'pnl'; account: string | null; notes: string[]; transactions?: number; added?: number; duplicates?: number;
    first_date?: string | null; last_date?: string | null; positions?: number }[];
}
export interface UploadResult { filename: string; ok: boolean; error?: string; document?: LedgerDocument; proposals?: Proposal[] }
export interface Transaction { id: string; account_id: string; date: string; amount: string; description: string; memo: string | null; category: string; category_source: 'user' | 'rule' | 'bank' | 'builtin' | 'default'; flow: 'income' | 'expense' | 'transfer' }
export interface LedgerAccount { id: string; kind: string; name: string; institution: string | null; last4: string | null; balance: string | null; balance_date: string | null; transactions: number; first_date: string | null; last_date: string | null }
export interface Category { key: string; label: string; flow: 'income' | 'expense' | 'transfer' }
export interface Cashflow {
  months: string[]; complete?: boolean; monthly: { month: string; income: string; expenses: string; net: string; complete: boolean }[];
  average_income: string | null; average_expenses: string | null; savings_rate: number | null; range: { start: string; end: string } | null;
  by_category: { category: string; label: string; flow: string; monthly: string }[];
  recurring: { kind: string; merchant: string; monthly_payment: string; months_seen: number }[]; accounts: LedgerAccount[];
}
export interface Rule { id: string; pattern: string; category: string }

export const ledgerPath = (sheetId: string, rest = '') => `/api/ledger/v1/ledger/sheets/${sheetId}${rest}`;

/** JSON from the ledger proxy; errors carry the service's message. */
export async function ledger<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, { ...init, cache: 'no-store', headers: init.body instanceof FormData ? init.headers : { 'Content-Type': 'application/json', ...init.headers } });
  let body: unknown;
  try { body = await response.json(); } catch { throw new Error('The ledger service returned an unreadable response.'); }
  if (!response.ok && !(response.status === 400 && (body as { results?: unknown }).results)) throw new Error((body as { error?: string }).error || `Request failed (${response.status}).`);
  return body as T;
}

/** "Chase checking: $8,412.55" proposals needing input first, then by confidence. */
export function sortProposals(proposals: Proposal[]): Proposal[] {
  const rank = { high: 0, medium: 1, low: 2 };
  return [...proposals].sort((a, b) => Number(b.kind === 'item' && !b.needs.length) - Number(a.kind === 'item' && !a.needs.length) || rank[a.confidence] - rank[b.confidence] || a.title.localeCompare(b.title));
}

export const SOURCE_LABELS: Record<Transaction['category_source'], string> = { user: 'you', rule: 'your rule', bank: 'bank', builtin: 'auto', default: 'unsorted' };

/** Signed money for a transaction list: +$4,200.00 / −$84.12. */
export function signed(amount: string): string {
  const value = Number(amount);
  const text = Math.abs(value).toLocaleString('en-US', { style: 'currency', currency: 'USD' });
  return value < 0 ? `−${text}` : `+${text}`;
}
