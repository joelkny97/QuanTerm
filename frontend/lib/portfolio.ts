/** Paper portfolio shapes from the books and summary endpoints. Decimal values arrive as strings. */
import type { Tick } from './market-socket.ts';

export type InstrumentKind = 'stock' | 'etf' | 'crypto' | 'option';
export interface Instrument {
  id: string; symbol: string; kind: InstrumentKind; quantity: string; multiplier: string; average_cost: string;
  mark: string | null; mark_time: string | null; market_value: string; unrealized_pnl: string;
  underlying?: string; right?: string; expiry?: string; strike?: string;
}
export interface Order { id: string; instrument_id: string; symbol: string; side: string; type: string; quantity: string; limit_price: string | null; status: string }
export interface Fill { id: string; symbol: string; side: string; quantity: string; price: string; fee: string; multiplier: string; timestamp: string }
export interface Book { id: string; name: string; cash: string; equity: string; market_value: string; realized_pnl: string; unrealized_pnl: string; instruments: Instrument[]; orders: Order[]; fills: Fill[] }

export interface SummaryPosition {
  book_id: string; book: string; id: string; symbol: string; kind: InstrumentKind; quantity: string; multiplier: string; average_cost: string;
  mark: string | null; mark_time: string | null; mark_source: 'market' | 'book' | null; market_value: string; unrealized_pnl: string; day_change_percent: number | null;
  underlying?: string; right?: string; expiry?: string; strike?: string;
  greeks?: PositionGreeks;
}
/** Dollar greeks: delta as stock-equivalent exposure, gamma per 1% move, vega per vol point, theta per day. */
export interface GreekTotals { dollar_delta: number; gamma_1pct: number; vega: number; theta: number }
export interface PositionGreeks extends GreekTotals { underlying: string | null; delta_units: number; iv: number | null; status: string }
export interface Summary {
  as_of: string;
  totals: Record<'cash' | 'market_value' | 'equity' | 'unrealized_pnl' | 'realized_pnl' | 'day_pnl', string>;
  books: { id: string; name: string; cash: string; equity: string; unrealized_pnl: string; day_pnl: string; positions: number }[];
  positions: SummaryPosition[];
  exposure: { asset_class: string; market_value: string; weight: number }[];
  greeks?: { totals: GreekTotals; by_underlying: (GreekTotals & { underlying: string; delta_units: number })[] };
  assumptions: string[];
}

export const MARKET_KINDS: readonly InstrumentKind[] = ['stock', 'etf', 'crypto'];

export function instrumentLabel(item: Pick<Instrument, 'symbol' | 'kind' | 'underlying' | 'expiry' | 'strike' | 'right'>): string {
  return item.kind === 'option' ? `${item.symbol} · ${item.underlying} ${item.expiry} ${item.strike} ${item.right}` : `${item.symbol} · ${item.kind}`;
}

export interface LivePosition { mark: number | null; market_value: number; unrealized_pnl: number; live: boolean }

/** Revalue a position at a live tick (stocks, ETFs, crypto only). */
export function livePosition(item: Pick<Instrument, 'kind' | 'quantity' | 'multiplier' | 'average_cost' | 'mark' | 'market_value' | 'unrealized_pnl'>, tick?: Tick): LivePosition {
  const quantity = Number(item.quantity), multiplier = Number(item.multiplier);
  if (!tick || !MARKET_KINDS.includes(item.kind)) {
    return { mark: item.mark === null ? null : Number(item.mark), market_value: Number(item.market_value), unrealized_pnl: Number(item.unrealized_pnl), live: false };
  }
  return { mark: tick.p, market_value: quantity * tick.p * multiplier, unrealized_pnl: quantity * (tick.p - Number(item.average_cost)) * multiplier, live: true };
}

/** Sum position greeks (e.g. one book's) overall and by underlying. */
export function totalGreeks(positions: SummaryPosition[]): { totals: GreekTotals; byUnderlying: (GreekTotals & { underlying: string })[] } {
  const zero = (): GreekTotals => ({ dollar_delta: 0, gamma_1pct: 0, vega: 0, theta: 0 });
  const totals = zero();
  const groups = new Map<string, GreekTotals>();
  for (const position of positions) {
    const greeks = position.greeks;
    if (!greeks) continue;
    const key = greeks.underlying ?? position.symbol;
    const group = groups.get(key) ?? zero();
    for (const field of ['dollar_delta', 'gamma_1pct', 'vega', 'theta'] as const) { totals[field] += greeks[field]; group[field] += greeks[field]; }
    groups.set(key, group);
  }
  return { totals, byUnderlying: [...groups.entries()].map(([underlying, value]) => ({ underlying, ...value })).sort((a, b) => Math.abs(b.dollar_delta) - Math.abs(a.dollar_delta)) };
}
