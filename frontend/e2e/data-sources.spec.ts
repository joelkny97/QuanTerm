import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

test('settings is the one place to configure data sources; pages start on the default', async ({ page, request }) => {
  await mockMarkets(page);
  await page.goto('/settings');
  await expect(page.locator('.statusbar')).not.toContainText('Alpha Vantage');
  const panel = page.locator('#data-sources');
  await expect(panel.getByRole('region', { name: 'Yahoo Finance' })).toContainText('Ready');
  const tiingo = panel.getByRole('region', { name: 'Tiingo' });
  await expect(tiingo).toContainText('Needs a key');
  await tiingo.getByLabel('Tiingo API token').fill('e2e-secret-token-4321');
  await tiingo.getByRole('button', { name: 'Save' }).click();
  await expect(tiingo).toContainText('Ready');
  await expect(tiingo).toContainText('…4321 · from these settings');
  expect(JSON.stringify(await (await request.get('/api/v1/data-sources')).json())).not.toContain('e2e-secret-token');

  await page.route('**/api/v1/data-sources/tiingo/test', route => route.fulfill({ json: { provider: 'tiingo', label: 'Tiingo', ok: true, detail: 'AAPL: 7 daily bars, last close 250 on 2026-10-23', ms: 120 } }));
  await tiingo.getByRole('button', { name: 'Test connection' }).click();
  await expect(tiingo.getByRole('status')).toContainText('AAPL: 7 daily bars');

  await panel.getByLabel('Default price history source').selectOption('tiingo_daily');
  await expect(panel.getByRole('status').first()).toContainText('Default price history source updated');
  await page.goto('/data/historical');
  await expect(page.getByLabel('Data source')).toHaveValue('tiingo_daily');
  await expect(page.getByRole('link', { name: 'Manage sources' })).toHaveAttribute('href', '/settings#data-sources');
  await expect(page.getByLabel('Interval')).toHaveValue('1d');
  await expect(page.getByLabel('Interval').locator('option')).toHaveCount(1);

  // Put things back for other specs.
  await request.put('/api/v1/data-sources/defaults', { data: { history: 'yahoo_daily' } });
  await request.patch('/api/v1/data-sources/tiingo', { data: { clear: true } });
});
