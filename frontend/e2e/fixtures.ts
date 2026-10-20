import type { Page, WebSocketRoute } from '@playwright/test';

const GROUPS: Record<string, [string, string, string, string, number][]> = {
  // symbol, name, asset_class, region, price
  indices: [['^GSPC', 'S&P 500', 'index', 'americas', 5000], ['^DJI', 'Dow Jones Industrial', 'index', 'americas', 40000], ['^FTSE', 'FTSE 100', 'index', 'emea', 8000], ['^N225', 'Nikkei 225', 'index', 'apac', 38000]],
  headline: [['^GSPC', 'S&P 500', 'index', 'americas', 5000], ['EURUSD=X', 'EUR/USD', 'fx', 'global', 1.1], ['BTC-USD', 'Bitcoin', 'crypto', 'global', 80000]],
  fx: [['EURUSD=X', 'EUR/USD', 'fx', 'global', 1.1], ['USDJPY=X', 'USD/JPY', 'fx', 'global', 150]],
  rates: [['^TNX', 'US 10-year yield', 'rate', 'americas', 4.2]],
  commodities: [['GC=F', 'Gold', 'commodity', 'global', 2400]],
  crypto: [['BTC-USD', 'Bitcoin', 'crypto', 'global', 80000]],
  futures: [['ES=F', 'E-mini S&P 500', 'future', 'global', 5010]],
};

export function marketRow([symbol, name, asset_class, region, price]: [string, string, string, string, number], index = 0) {
  const change_percent = index % 2 ? -0.5 - index / 10 : 0.5 + index / 10;
  const previous_close = price / (1 + change_percent / 100);
  return { symbol, name, asset_class, region, exchange: 'NYSE', currency: 'USD', timezone: 'America/New_York', price, previous_close, change: price - previous_close, change_percent,
    timestamp: '2026-10-12T15:00:00Z', status: 'ok', spark: [1, 2, 1.5, 3, 2.5], session: { state: 'open', local_time: '11:00' } };
}

/** Mock market REST endpoints and the stream socket. Returns the socket route once a page connects. */
export async function mockMarkets(page: Page, onSocket?: (socket: WebSocketRoute) => void) {
  // Market headlines come from live RSS feeds; tests that need them mock their own.
  await page.route('**/api/v1/news/market**', route => route.fulfill({ json: { items: [], trending: {}, industries: {}, errors: {}, sources: [] } }));
  await page.route('**/api/v1/markets/overview**', route => {
    const group = new URL(route.request().url()).searchParams.get('group') ?? 'indices';
    return route.fulfill({ json: { group, as_of: '2026-10-12T15:00:00Z', rows: (GROUPS[group] ?? []).map(marketRow) } });
  });
  await page.route('**/api/v1/instruments/**', route => {
    const symbol = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!);
    const known = Object.values(GROUPS).flat().find(item => item[0] === symbol) ?? [symbol, symbol, 'equity', 'americas', 100] as [string, string, string, string, number];
    const rows = Array.from({ length: 12 }, (_, i) => ({ timestamp: `2026-10-12T${String(13 + Math.floor(i / 12)).padStart(2, '0')}:${String((i * 5) % 60).padStart(2, '0')}:00Z`, open: known[4], high: known[4] + 1, low: known[4] - 1, close: known[4] + i / 10, volume: 100 }));
    return route.fulfill({ json: { ...marketRow(known), rows } });
  });
  await page.routeWebSocket(/:5002\/?$/, socket => {
    socket.send(JSON.stringify({ type: 'status', upstream: 'connected', symbols: 0, clients: 1 }));
    onSocket?.(socket);
  });
}
