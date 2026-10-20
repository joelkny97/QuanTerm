/** Armed strategies and live signals (see quanterm/live/signals.py). */

export interface LiveSignal {
  id: string;
  armed_id: string;
  name: string;
  symbol: string;
  session: string;
  decision_time: string | null;
  target_weight: number | null;
  previous_weight: number | null;
  action: string;
  changed: boolean;
  reason: string;
  close: number | null;
  created_at: string;
  /** Portfolio strategies: target weights by symbol and per-name instructions. */
  kind?: 'portfolio';
  targets?: Record<string, number> | null;
  changes?: { symbol: string; action: string; from: number; to: number }[];
}

export interface ArmedStrategy {
  id: string;
  kind?: 'portfolio';
  name: string;
  symbol: string;
  status: 'active' | 'paused';
  created_at: string;
  last_run_at: string | null;
  last_session: string | null;
  last_error: string | null;
  config: Record<string, unknown>;
  latest: LiveSignal | null;
}

/** Target position in words: "Long 100%", "Short 50%", "Flat". */
export function positionLabel(weight: number | null | undefined): string {
  if (weight === null || weight === undefined) return 'No signal yet';
  if (Math.abs(weight) < 1e-9) return 'Flat';
  return `${weight > 0 ? 'Long' : 'Short'} ${Math.round(Math.abs(weight) * 100)}%`;
}

export function actionTone(action: string): '' | 'positive' | 'negative' {
  if (action.includes('long') && !action.startsWith('exit')) return 'positive';
  if (action.includes('short') || action.startsWith('exit')) return 'negative';
  return '';
}

/** "AAPL 33% · MSFT 33% · …" for portfolio targets; the single-name label otherwise. */
export function targetLabel(signal: LiveSignal | null | undefined): string {
  if (!signal) return 'No signal yet';
  if (signal.kind === 'portfolio') {
    const entries = Object.entries(signal.targets ?? {}).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
    if (!signal.targets) return 'No decision yet';
    return entries.length ? entries.slice(0, 4).map(([symbol, weight]) => `${symbol} ${Math.round(weight * 100)}%`).join(' · ') + (entries.length > 4 ? ` +${entries.length - 4}` : '') : 'All cash';
  }
  return positionLabel(signal.target_weight);
}

/** "buy CCC · sell BBB · increase AAA" for a portfolio rebalance. */
export function changesLabel(signal: LiveSignal): string {
  return (signal.changes ?? []).map(change => `${change.action} ${change.symbol}`).join(' · ');
}
