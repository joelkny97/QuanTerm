import { test, expect } from '@playwright/test';

const csv = ['Date,Open,High,Low,Close,Volume', ...Array.from({ length: 40 }, (_, i) => {
  const day = new Date(Date.UTC(2024, 0, 1) + i * 864e5).toISOString().slice(0, 10);
  const close = 50 + Math.sin(i / 5) * 3 + i * 0.1;
  return `${day},${close - 0.2},${close + 1},${close - 1},${close},${1000 + i}`;
})].join('\n');

test('uploading a file creates a dataset that opens in research', async ({ page }) => {
  await page.goto('/data/connectors');
  await expect(page.getByRole('link', { name: 'Connectors', exact: true })).toHaveAttribute('aria-current', 'page');
  const name = `UP${Date.now() % 100000}`;
  await page.getByLabel('Name / symbol').fill(name);
  await page.getByLabel('Data file').setInputFiles({ name: 'prices.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
  await page.getByRole('button', { name: 'Import data' }).click();
  await expect(page.getByRole('heading', { name: `${name} · 40 rows` })).toBeVisible();
  await expect(page.getByRole('figure', { name: `${name} imported series` })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use in backtest' })).toBeEnabled();
  await expect(page.getByRole('link', { name: new RegExp(`^${name}`) })).toBeVisible();
  await page.getByRole('link', { name: 'Open in research' }).click();
  await expect(page).toHaveURL(/\/research\?symbols=/);
  await expect(page.getByLabel(`${name} data`)).toHaveValue(/[a-f0-9]{32}/);
});

test('FRED and crypto forms submit the expected requests and surface errors', async ({ page }) => {
  const requests: Record<string, unknown>[] = [];
  const preview = Array.from({ length: 5 }, (_, i) => ({ timestamp: `2024-01-0${i + 1}`, open: 4, high: 4, low: 4, close: 4 + i / 10, volume: null }));
  await page.route('**/api/v1/connectors/fred', route => { requests.push(route.request().postDataJSON()); return route.fulfill({ status: 201, json: { id: 'a'.repeat(32), symbol: 'DGS10', provider: 'FRED', kind: 'series', bar_count: 5, start: '2024-01-01', end: '2024-01-05', backtest_ready: false, validation_error: 'Single-value series', mapping: { timestamp: 'date', close: 'value' }, columns: [], provenance: {}, preview } }); });
  await page.route('**/api/v1/connectors/crypto', route => { requests.push(route.request().postDataJSON()); return route.fulfill({ status: 400, json: { error: 'kraken request failed: rate limited' } }); });
  await page.goto('/data/connectors');
  await page.getByRole('button', { name: 'FRED macro', exact: true }).click();
  await page.getByRole('button', { name: 'UNRATE', exact: true }).click();
  await page.getByRole('button', { name: 'Import data' }).click();
  await expect(page.getByRole('heading', { name: 'DGS10 · 5 rows' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use in backtest' })).toBeDisabled();
  expect(requests[0]).toMatchObject({ series_id: 'UNRATE', start: '2020-01-01' });
  await page.getByRole('button', { name: 'Crypto exchange', exact: true }).click();
  await page.getByLabel('Exchange venue').selectOption('kraken');
  await page.getByLabel('Crypto pair').fill('eth/usd');
  await page.getByRole('button', { name: 'Import data' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Import failed' })).toContainText('rate limited');
  expect(requests[1]).toMatchObject({ exchange: 'kraken', pair: 'ETH/USD', timeframe: '1d' });
});
