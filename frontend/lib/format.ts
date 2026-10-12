/** Shared display formatters. Inputs may be numbers or decimal strings from the API. */

export function money(value: number | string, currency = 'USD'): string {
  return Number(value).toLocaleString('en-US', { style: 'currency', currency, maximumFractionDigits: 2 });
}

/** Fractional value (0.0125) as a percentage ("1.25%"). */
export function percent(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined || !Number.isFinite(value) ? '—' : `${(value * 100).toFixed(digits)}%`;
}

/** Value already in percentage points (1.25) with an explicit sign ("+1.25%"). */
export function signedPercent(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value >= 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

export function price(value: unknown, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })
    : '—';
}

export function number(value: unknown, maximumFractionDigits = 2): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('en-US', { maximumFractionDigits }) : '—';
}

export function dateUTC(value: string): string {
  return new Date(value).toLocaleDateString('en-US', { timeZone: 'UTC' });
}

/** Direction class for coloring a signed value. */
export function tone(value: number | null | undefined): '' | 'positive' | 'negative' {
  if (value === null || value === undefined || !Number.isFinite(value) || value === 0) return '';
  return value > 0 ? 'positive' : 'negative';
}

export function errorMessage(error: unknown, fallback = 'Something went wrong.'): string {
  if (error instanceof Error) return error.message;
  return typeof error === 'string' && error ? error : fallback;
}
