import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

test.beforeEach(async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [
    {symbol: 'AMZN', source: 'yahoo_quotes', price: 123.45, change_percent: 1.2, timestamp: '2026-01-05T21:00:00Z', status: 'ok'},
  ] } }));
});

test('home watchlist is saved and reports create portfolio and execution books', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('region', { name: 'Market monitor' })).toContainText('123.45');
  await page.getByText('Manage saved tickers', { exact: true }).click();
  await page.getByLabel('Watchlist symbol').fill('TSM');
  await page.getByRole('button', { name: 'Save ticker', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Remove TSM yahoo_quotes' })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Remove TSM yahoo_quotes' })).toBeVisible();
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: 'Backtest', exact: true }).click();
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete');
  await page.getByRole('link', { name: 'Library', exact: true }).click();
  await page.getByRole('button', { name: /DEMO.*moving_average/ }).first().click();
  await expect(page.getByRole('figure', { name: 'Equity comparison for DEMO' })).toBeVisible();
  await page.getByLabel('Save a named portfolio snapshot').fill('Browser research portfolio');
  await page.getByRole('button', { name: 'Save portfolio', exact: true }).click();
  await page.getByRole('button', { name: 'Portfolios', exact: true }).click();
  await page.getByRole('button', { name: /Browser research portfolio/ }).first().click();
  await expect(page.getByRole('heading', { name: 'Portfolio book', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Order books', exact: true }).click();
  await page.getByRole('button', { name: /DEMO/ }).first().click();
  await expect(page.getByRole('heading', { name: 'Simulated execution book' })).toBeVisible();
});

test('sources and option capture have dedicated screens', async ({ page }) => {
  await page.goto('/sources');
  await expect(page).toHaveURL('/settings');
  await expect(page.locator('#data-sources').getByRole('heading', { name: 'Yahoo Finance', exact: true })).toBeVisible();
  await expect(page.locator('#data-sources').getByRole('heading', { name: 'Alpha Vantage', exact: true })).toBeVisible();
  await page.route('**/api/v1/data/options', route => route.fulfill({ json: {
    id: 'a'.repeat(32), symbol: 'AMZN', rows: [{symbol: 'AMZN', option_type: 'call', strike: 100, bid: 1, ask: 2}], fetched_at: '2026-01-05T21:00:00Z',
  } }));
  await page.getByRole('link', { name: 'Data', exact: true }).click();
  await page.getByRole('link', { name: 'Options', exact: true }).click();
  await page.getByRole('button', { name: 'Fetch options', exact: true }).click();
  await expect(page.getByRole('cell', { name: 'call', exact: true })).toBeVisible();
});

test('library imports a CLI-compatible JSONL dataset and exports it', async ({ page }) => {
  await page.goto('/library');
  await page.getByRole('button', { name: 'Datasets', exact: true }).click();
  const row = {symbol: 'UPLOAD', timestamp: '2026-01-05', open: 100, high: 102, low: 99, close: 101, volume: 1000};
  const imported = page.waitForResponse(response => response.url().endsWith('/api/v1/data/import') && response.request().method() === 'POST');
  await page.getByLabel('Import saved dataset').setInputFiles({ name: 'research.jsonl', mimeType: 'application/x-ndjson', buffer: Buffer.from(JSON.stringify(row) + '\n') });
  expect((await imported).ok()).toBe(true);
  await expect(page.getByLabel('Import saved dataset')).toBeEnabled();
  await page.getByRole('button', { name: /UPLOAD.*imported/ }).first().click();
  const downloading = page.waitForEvent('download');
  await page.getByRole('link', { name: 'Download data' }).click();
  expect((await downloading).suggestedFilename()).toMatch(/\.csv$/);
  await page.getByRole('button', { name: 'Use in backtest' }).click();
  await expect(page.getByLabel('Symbol', { exact: true })).toHaveValue('UPLOAD');
});
