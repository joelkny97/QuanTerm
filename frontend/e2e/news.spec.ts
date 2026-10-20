import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const item = (id: string, title: string, extra: object = {}) => ({ id, provider: 'google_news', source: 'CNBC', kind: 'news', title, summary: '', url: `https://example.com/${id}`,
  published_at: new Date(Date.now() - 3600_000).toISOString(), author: null, tickers: ['AAPL'], sentiment: 0.5, direction: 'bullish', price_action: [], events: [], industries: [], ...extra });

test('the markets home shows top news with links and trending tickers', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  await page.route('**/api/v1/news/market**', route => route.fulfill({ json: { items: [item('m1', 'Tesla rallies 3% on delivery beat', { tickers: ['TSLA'], price_action: [{ type: 'move', percent: 3, direction: 'up' }] })],
    trending: { TSLA: 4 }, industries: { autos_ev: 2 }, errors: {}, sources: ['CNBC'] } }));
  await page.goto('/');
  const panel = page.locator('section.panel').filter({ hasText: 'Top news' });
  const newsTop = await panel.boundingBox();
  const boardTop = await page.locator('.home-grid').first().boundingBox();
  expect(newsTop!.y).toBeLessThan(boardTop!.y);
  await expect(panel.getByRole('link', { name: 'Tesla rallies 3% on delivery beat' })).toHaveAttribute('href', 'https://example.com/m1');
  await expect(panel.getByText('▲3%')).toBeVisible();
  await panel.getByRole('link', { name: '$TSLA · 4' }).click();
  await expect(page).toHaveURL('/data/news?symbol=TSLA');
});

test('news & social tab shows sentiment, co-mentions, price action and filters by kind', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  await page.route('**/api/v1/news/AAPL?*', route => route.fulfill({ json: {
    symbol: 'AAPL', note: 'Every fetch is stored.', status: { fetched: true, fetched_at: '2026-10-20T20:00:00Z', errors: { reddit: 'HTTP 429' } },
    summary: { count: 2, news: 1, social: 1, sentiment: 0.12, bullish_share: 0.5, bearish_share: 0.5, sources: { CNBC: 1, StockTwits: 1 }, events: { analyst: 1 }, industries: { ai: 1 },
      co_mentions: { NVDA: 3 }, price_action: [{ type: 'option', strike: 335, right: 'put', title: 'those 335 puts', url: 'https://stocktwits.com/message/1', published_at: null }],
      daily: [{ date: '2026-10-19', mentions: 1, sentiment: 0.5, bullish: 1, bearish: 0 }, { date: '2026-10-20', mentions: 1, sentiment: -0.5, bullish: 0, bearish: 1 }] },
    items: [item('a', 'Apple gets an upgrade', { events: ['analyst'] }), item('b', '$AAPL those 335 puts', { kind: 'social', source: 'StockTwits', direction: 'bearish', sentiment: -0.6, price_action: [{ type: 'option', strike: 335, right: 'put' }] })],
  } }));
  await page.goto('/data/news?symbol=AAPL');
  await expect(page.getByRole('link', { name: 'News & social', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'AAPL · 2 items' })).toBeVisible();
  await expect(page.getByText(/unavailable: reddit/)).toBeVisible();
  await expect(page.locator('.kpi').filter({ hasText: 'Co-mentioned' })).toContainText('NVDA');
  await expect(page.getByRole('figure', { name: 'AAPL mentions per day' })).toBeVisible();
  await page.getByRole('button', { name: 'Social', exact: true }).click();
  await expect(page.getByRole('link', { name: 'Apple gets an upgrade' })).toHaveCount(0);
  await expect(page.locator('.news-list').getByText('335 puts', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('news routes pass through the API proxy', async ({ request }) => {
  const catalog = await request.get('/api/v1/news/catalog');
  expect(catalog.ok()).toBeTruthy();
  expect((await catalog.json()).sources.map((source: { key: string }) => source.key)).toContain('stocktwits');
  expect((await request.get('/api/v1/news/AAPL?days=abc')).status()).toBe(400);
});
