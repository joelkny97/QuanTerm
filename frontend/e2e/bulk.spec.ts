import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const CATALOG = { groups: [{ name: 'Indices', baskets: [{ key: 'sp500', label: 'S&P 500', via: 'VOO' }, { key: 'nasdaq100', label: 'Nasdaq-100', via: 'QQQ' }] }], custom: [{ key: 'watchlist', label: 'Your watchlist' }] };
const SP500 = { key: 'sp500', label: 'S&P 500', group: 'Indices', symbols: ['AAPL', 'MSFT', 'NVDA'], as_of: '2026-06-30', source: 'VOO holdings (SEC N-PORT 0000)', unmatched: 2 };
const SIC = { key: 'sic:3674', label: 'Semiconductors (SIC 3674)', group: 'SEC industries', symbols: ['NVDA', 'AMD', 'INTC'], as_of: null, source: 'SEC EDGAR', unmatched: 0 };

test('bulk download: pick a list, edit the selection, run a feed and download', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/baskets', route => route.fulfill({ json: CATALOG }));
  await page.route('**/api/v1/data/baskets/sp500', route => route.fulfill({ json: SP500 }));
  await page.route('**/api/v1/data/baskets/sic?q=*', route => route.fulfill({ json: { codes: [{ code: '3674', office: 'Office of Manufacturing', industry: 'Semiconductors & Related Devices' }] } }));
  await page.route('**/api/v1/data/baskets/sic:3674', route => route.fulfill({ json: SIC }));
  let submitted: Record<string, unknown> | null = null;
  const id = 'a'.repeat(32);
  const done = { id, feed: 'fundamentals', label: 'Financial statements', basket: null, status: 'partial', created_at: '2026-10-21T12:00:00Z', finished_at: '2026-10-21T12:00:05Z',
    done: 4, total: 4, rows: 120, results: { AMD: { ok: true, rows: 40 }, INTC: { ok: true, rows: 40 }, NVDA: { ok: true, rows: 40 }, TSM: { ok: false, rows: 0, error: 'no data for this symbol' } } };
  await page.route('**/api/v1/data/bulk', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { jobs: submitted ? [{ ...done, failed: 1 }] : [] } });
    submitted = route.request().postDataJSON();
    return route.fulfill({ status: 202, json: { ...done, status: 'running', done: 1, rows: 40, results: {} } });
  });
  await page.route(`**/api/v1/data/bulk/${id}`, route => route.fulfill({ json: done }));

  await page.route('**/api/v1/fundamentals/**', route => route.fulfill({ status: 503, json: { error: 'offline in tests' } }));
  await page.goto('/data/fundamentals');
  const saved = page.getByLabel('Saved symbols');
  const bulk = page.getByRole('button', { name: /^Bulk download/ });
  await page.getByLabel('Add symbol').fill('msft, nvda');
  await page.getByLabel('Add symbol').press('Enter');
  await expect(saved.getByRole('button', { name: 'NVDA', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await saved.getByRole('button', { name: 'MSFT', exact: true }).click();
  await expect(saved.getByRole('button', { name: 'MSFT', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await page.goto('/data/events');  // saved chips follow to every data page
  await expect(saved.getByRole('button', { name: 'NVDA', exact: true })).toBeVisible();
  await saved.getByRole('button', { name: 'Remove AAPL' }).click();
  await expect(bulk).toBeDisabled();  // bulk needs two or more ticked symbols
  await page.getByLabel('Select MSFT for bulk download').check();
  await expect(bulk).toBeDisabled();
  await page.getByLabel('Select all').check();
  await expect(bulk).toHaveText('Bulk download (2)');
  await page.goto('/data/fundamentals');
  await page.getByLabel('Select all').check();
  await bulk.click();
  const dialog = page.getByRole('dialog', { name: 'Bulk download' });
  await expect(dialog.getByText('3 selected')).toBeVisible();  // the page's own AAPL is a chip again
  await dialog.getByLabel('Period', { exact: true }).selectOption('FY');
  await dialog.getByRole('button', { name: 'Use list' }).click();
  await expect(dialog.getByText('3 selected')).toBeVisible();
  await expect(dialog.getByText(/as of 2026-06-30 .* 2 holdings without a listed ticker/)).toBeVisible();
  await dialog.getByLabel('SEC industry (SIC)').fill('semi');
  await dialog.getByRole('button', { name: '3674 · Semiconductors & Related Devices' }).click();
  await expect(dialog.getByLabel('Selected symbols')).toHaveText(/NVDA.*AMD.*INTC/);
  await dialog.getByLabel('Symbols to add').fill('tsm, amd bad!');
  await dialog.getByLabel('Symbols to add').press('Enter');
  await expect(dialog.getByText(/Skipped BAD!/)).toBeVisible();
  await dialog.getByRole('button', { name: 'Remove INTC' }).click();
  await dialog.getByRole('button', { name: 'Remove TSM' }).click();
  await dialog.getByLabel('Symbols to add').fill('INTC TSM');
  await dialog.getByLabel('Symbols to add').press('Enter');
  await expect(dialog.getByText('4 selected')).toBeVisible();

  await dialog.getByRole('button', { name: 'Start download · 4 symbols' }).click();
  await expect.poll(() => submitted).toEqual({ feed: 'fundamentals', symbols: ['NVDA', 'AMD', 'INTC', 'TSM'], params: { period: 'FY', limit: '8' }, basket: null });
  await expect(dialog.getByText('3 of 4 symbols · 120 rows · 1 failed').first()).toBeVisible();
  await expect(dialog.locator('.bulk-failures')).toContainText('TSM');
  await expect(dialog.getByRole('link', { name: 'Download CSV' })).toHaveAttribute('href', `/api/v1/data/bulk/${id}/download?format=csv`);
  await expect(dialog.getByRole('link', { name: /ZIP/ }).first()).toHaveAttribute('href', `/api/v1/data/bulk/${id}/download?format=zip`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('bulk routes pass through the proxy and are validated', async ({ request }) => {
  const feeds = await (await request.get('/api/v1/data/bulk/feeds')).json();
  expect(feeds.feeds.map((feed: { key: string }) => feed.key)).toContain('options_chain');
  expect((await request.post('/api/v1/data/bulk', { data: { feed: 'history', symbols: [] } })).status()).toBe(400);
  expect((await request.post('/api/v1/data/bulk', { data: { feed: 'nope', symbols: ['AAPL'] } })).status()).toBe(400);
  expect((await request.get(`/api/v1/data/bulk/${'b'.repeat(32)}`)).status()).toBe(404);
  expect((await request.get('/api/v1/data/baskets/..%2Fetc')).status()).toBe(404);
  expect((await request.get('/api/v1/data/baskets/catalog')).status()).toBe(404);
});
