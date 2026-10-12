import { test, expect } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('backtest, Highcharts curves, export, and recent runs use the Python API', async ({ page }) => {
  await page.goto('/backtest');
  await expect(page.getByText('API connected')).toBeVisible();
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete');
  await expect(page.getByRole('heading', { name: 'Portfolio book' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Execution ledger' })).toBeVisible();
  const equity = page.getByRole('figure', { name: 'Equity comparison for DEMO' });
  await expect(equity.locator('svg.highcharts-root')).toBeVisible();
  const chartBounds = await equity.boundingBox();
  const svgBounds = await equity.locator('svg.highcharts-root').boundingBox();
  expect(svgBounds!.height).toBeLessThanOrEqual(chartBounds!.height);
  await expect(equity.locator('.highcharts-series-group .highcharts-graph')).toHaveCount(2);
  await page.getByRole('button', { name: 'Drawdown', exact: true }).click();
  const drawdown = page.getByRole('figure', { name: 'Drawdown comparison for DEMO' });
  await expect(drawdown.locator('.highcharts-yaxis-labels')).toContainText('%');
  await expect(drawdown.locator('.highcharts-series-group .highcharts-graph')).toHaveCount(2);
  await page.getByRole('button', { name: 'Equity', exact: true }).click();
  await expect(equity.locator('.highcharts-yaxis-labels')).toContainText('$');
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export JSON' }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^quanterm-DEMO-.*\.json$/);
  await page.screenshot({ path: '/private/tmp/quanterm-ui.png', fullPage: true });
  await page.reload();
  await page.getByRole('button', { name: /DEMO.*succeeded/ }).first().click();
  await expect(page.getByRole('status')).toHaveText('Run complete');
  await expect(page.getByText('Risk calculator', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('figure', { name: 'Equity comparison for DEMO' })).toBeVisible();
});

test('mobile layout and service failures stay usable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/backtest');
  await page.route('**/api/v1/backtests/jobs', route => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: 'Research service unavailable.' }) }));
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Unable to complete request' })).toContainText('Research service unavailable.');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await expect(page.getByRole('button', { name: 'Run backtest' })).toBeEnabled();
});

test('strategy documentation and a Donchian research book are available', async ({ page }) => {
  await page.goto('/strategies');
  for (const name of ['Buy & hold', 'Moving-average trend', 'Donchian breakout', 'Bollinger mean reversion', 'RSI mean reversion']) {
    await page.getByRole('link', {name, exact: true}).click();
    await expect(page.getByRole('heading', {name: 'Signals', exact: true})).toBeVisible();
    await page.getByRole('link', {name: '← All strategies'}).click();
  }
  await page.goto('/backtest');
  await page.getByRole('combobox', {name: 'Strategy', exact: true}).selectOption('donchian');
  await page.getByLabel('Lookback (bars)').fill('2');
  await page.getByRole('button', {name: 'Run backtest'}).click();
  await expect(page.getByRole('status')).toHaveText('Run complete');
  await expect(page.getByRole('heading', {name: 'DEMO · Donchian breakout'})).toBeVisible();
  await expect(page.getByRole('heading', {name: 'Portfolio book'})).toBeVisible();
});
