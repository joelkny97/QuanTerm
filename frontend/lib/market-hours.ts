/** Regular-session hours for headline exchanges. Holidays and half days are not modeled. */

export interface Exchange { code: string; timeZone: string; open: number; close: number }

export const CLOCKS: readonly Exchange[] = [
  { code: 'NY', timeZone: 'America/New_York', open: 9 * 60 + 30, close: 16 * 60 },
  { code: 'LDN', timeZone: 'Europe/London', open: 8 * 60, close: 16 * 60 + 30 },
  { code: 'TKY', timeZone: 'Asia/Tokyo', open: 9 * 60, close: 15 * 60 + 30 },
];

function localParts(date: Date, timeZone: string) {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone, weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(date);
  const get = (type: string) => parts.find(part => part.type === type)?.value ?? '';
  return { weekday: get('weekday'), hour: Number(get('hour')), minute: Number(get('minute')) };
}

export function localTime(date: Date, timeZone: string): string {
  const { hour, minute } = localParts(date, timeZone);
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
}

export function isOpen(exchange: Exchange, date: Date): boolean {
  const { weekday, hour, minute } = localParts(date, exchange.timeZone);
  if (weekday === 'Sat' || weekday === 'Sun') return false;
  const minutes = hour * 60 + minute;
  return minutes >= exchange.open && minutes < exchange.close;
}
