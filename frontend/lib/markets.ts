/** Market board rows from GET v1/markets/overview, and pure helpers for display. */
import type { Tick } from './market-socket.ts';

export interface Session { state: 'open' | 'closed' | 'break'; local_time: string }
export interface MarketRow {
  symbol: string; name: string; asset_class: string; exchange: string; currency: string; region: string; timezone: string;
  price?: number | null; previous_close?: number | null; change?: number | null; change_percent?: number | null;
  timestamp?: string | null; status: 'ok' | 'stale' | 'error'; error?: string; spark: number[]; session: Session;
}
export interface Overview { group: string; as_of: string; rows: MarketRow[] }
export interface InstrumentDetail extends MarketRow { rows: { timestamp: string; open: number | null; high: number | null; low: number | null; close: number; volume: number | null }[] }

export interface LiveQuote { price: number | null; change: number | null; change_percent: number | null; live: boolean }

/** Overlay a stream tick on a REST snapshot, recomputing change against the previous close. */
export function withLive(row: Pick<MarketRow, 'price' | 'previous_close' | 'change' | 'change_percent'>, tick?: Tick): LiveQuote {
  if (!tick) return { price: row.price ?? null, change: row.change ?? null, change_percent: row.change_percent ?? null, live: false };
  const previous = row.previous_close;
  if (previous) return { price: tick.p, change: tick.p - previous, change_percent: (tick.p / previous - 1) * 100, live: tick.src === 'stream' };
  return { price: tick.p, change: tick.c ?? row.change ?? null, change_percent: tick.cp ?? row.change_percent ?? null, live: tick.src === 'stream' };
}

/** Decimal places that match how each asset class is quoted. */
export function priceDigits(row: Pick<MarketRow, 'asset_class' | 'symbol'>, price?: number | null): number {
  if (row.asset_class === 'fx') return row.symbol.includes('JPY') ? 3 : 4;
  if (row.asset_class === 'rate') return 3;
  if (row.asset_class === 'crypto' && price !== null && price !== undefined && price < 10) return 4;
  return 2;
}

export function movers<T extends { change_percent: number | null }>(rows: readonly T[], count = 3): { up: T[]; down: T[] } {
  const ranked = rows.filter(row => row.change_percent !== null && Number.isFinite(row.change_percent)).sort((a, b) => b.change_percent! - a.change_percent!);
  return { up: ranked.filter(row => row.change_percent! > 0).slice(0, count), down: ranked.filter(row => row.change_percent! < 0).reverse().slice(0, count) };
}
