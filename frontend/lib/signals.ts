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
}

export interface ArmedStrategy {
  id: string;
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
