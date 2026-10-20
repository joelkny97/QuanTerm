/** News and social feed payloads (see services/api/news.py). */

export interface PriceAction { type: 'move' | 'option' | 'level'; percent?: number; direction?: 'up' | 'down' | null; strike?: number; right?: 'call' | 'put'; level?: number; verb?: string }

export interface NewsItem {
  id: string; provider: string; source: string; kind: 'news' | 'social'; title: string; summary: string; url: string; published_at: string | null;
  author: string | null; tickers: string[]; sentiment: number; direction: 'bullish' | 'bearish' | 'neutral'; price_action: PriceAction[];
  events: string[]; industries: string[];
}

export interface NewsSummary {
  count: number; news: number; social: number; sentiment: number | null; bullish_share: number | null; bearish_share: number | null;
  sources: Record<string, number>; events: Record<string, number>; industries: Record<string, number>; co_mentions: Record<string, number>;
  price_action: (PriceAction & { title: string; url: string; published_at: string | null })[];
  daily: { date: string; mentions: number; sentiment: number; bullish: number; bearish: number }[];
}

export interface NewsResult { symbol: string; status: { fetched: boolean; fetched_at: string; errors: Record<string, string> }; summary: NewsSummary; items: NewsItem[]; note: string }

export interface MarketNews { items: NewsItem[]; trending: Record<string, number>; industries: Record<string, number>; errors: Record<string, string>; sources: string[] }

/** "4m ago", "3h ago", "2d ago" relative to now. */
export function ago(stamp: string | null, now: number = Date.now()): string {
  if (!stamp) return '—';
  const minutes = Math.max(0, Math.round((now - Date.parse(stamp)) / 60000));
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 60 * 48) return `${Math.round(minutes / 60)}h ago`;
  return `${Math.round(minutes / 1440)}d ago`;
}

/** Short label for a parsed price-action phrase. */
export function actionLabel(action: PriceAction): string {
  if (action.type === 'move') return `${action.direction === 'down' ? '▼' : action.direction === 'up' ? '▲' : ''}${action.percent}%`;
  if (action.type === 'option') return `${action.strike} ${action.right}s`;
  return `${action.verb} ${action.level}`;
}
