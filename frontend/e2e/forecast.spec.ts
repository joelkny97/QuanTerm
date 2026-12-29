import { test, expect } from '@playwright/test';

function walk(symbol: string, n: number) {
  let seed = 7, price = 100;
  const random = () => { seed = (seed * 48271) % 2147483647; return seed / 2147483647 - 0.5; };
  return Array.from({ length: n }, (_, i) => {
    price *= Math.exp(0.0004 + random() * 0.02);
    const date = new Date(Date.UTC(2022, 0, 3) + i * 864e5).toISOString().slice(0, 10);
    return { symbol, timestamp: date, open: price, high: price * 1.01, low: price * 0.99, close: price, volume: 1000 };
  });
}

test('forecast lab projects a backtest, forecasts a dataset and shocks the portfolio', async ({ page, request }) => {
  const symbol = `FC${Date.now() % 100000}`;
  const rows = walk(symbol, 420);
  expect((await request.post('/api/v1/backtests/jobs', { data: { rows: rows.slice(-300), config: { symbol, strategy: 'buy_and_hold' } } })).ok()).toBeTruthy();
  const dataset = (await (await request.post('/api/v1/datasets', { data: { symbol, interval: '1d', rows } })).json()).id;
  let reportId = '';
  await expect.poll(async () => {
    const reports: { id: string; symbol: string }[] = (await (await request.get('/api/v1/reports')).json()).reports;
    reportId = reports.find(r => r.symbol === symbol)?.id ?? '';
    return reportId;
  }).not.toBe('');

  await page.goto('/forecast');
  await expect(page.getByRole('link', { name: 'Forecast', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.getByLabel('Projection source', { exact: true }).selectOption(reportId);
  await page.getByRole('button', { name: 'Run' }).click();
  await expect(page.getByText('Probability of loss')).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('figure', { name: `${symbol} · buy_and_hold projected equity` })).toBeVisible();

  await page.getByRole('button', { name: 'Price forecast', exact: true }).click();
  await page.getByLabel('Forecast symbol').fill(symbol);
  await page.getByLabel('Forecast data').selectOption(dataset);
  await page.getByLabel('Forecast model').selectOption('drift');
  await page.getByLabel('Forecast horizon').fill('10');
  await page.getByRole('button', { name: 'Run' }).click();
  await expect(page.getByText('Relative MAE vs random walk')).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('figure', { name: `${symbol} price forecast` })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Rolling-origin backtest' })).toBeVisible();

  await page.getByRole('button', { name: 'Portfolio shock', exact: true }).click();
  await page.getByLabel('etf shock').fill('-30');
  await page.getByRole('button', { name: 'Run' }).click();
  await expect(page.getByText('Shock P&L')).toBeVisible({ timeout: 30000 });

  await expect(page.getByRole('button', { name: new RegExp(`^${symbol}.*forecast`) })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('Monte Carlo model in Price forecast estimates drift and volatility and simulates GBM paths with model comparison', async ({ page, request }) => {
  const symbol = `MC${Date.now() % 100000}`;
  const dataset = (await (await request.post('/api/v1/datasets', { data: { symbol, interval: '1d', rows: walk(symbol, 600) } })).json()).id;
  await page.goto('/forecast');
  await page.getByRole('button', { name: 'Price forecast' }).click();
  await expect(page.getByRole('button', { name: 'Price simulation' })).toHaveCount(0);
  await page.getByLabel('Forecast symbol').fill(symbol);
  await page.getByLabel('Forecast data').selectOption(dataset);
  await page.getByLabel('Forecast model').selectOption('mc:gbm');
  await expect(page.getByLabel('Forecast horizon')).toHaveCount(0);
  await page.getByLabel('Simulation horizon').fill('60');
  await page.getByLabel('Simulation paths').fill('2000');
  await page.getByLabel('Calibration origins').fill('4');
  await page.getByRole('button', { name: 'Run' }).click();
  await expect(page.getByText('Probability of a gain')).toBeVisible({ timeout: 60000 });
  const chart = page.getByRole('figure', { name: `${symbol} Monte Carlo price paths` });
  await expect(chart.locator('.highcharts-legend')).toContainText('Sample paths');
  await expect(chart.locator('.highcharts-legend')).toContainText('Mean');
  await expect(page.getByRole('heading', { name: 'GBM closed form vs simulation' })).toBeVisible();
  await expect(page.getByText('Volatility σ (annual)')).toBeVisible();
  const comparison = page.locator('.panel', { has: page.getByRole('heading', { name: 'Model comparison' }) });
  for (const label of ['Geometric Brownian motion', 'Merton jump diffusion', 'GARCH(1,1) volatility clustering']) await expect(comparison.getByRole('cell', { name: new RegExp(`^${label.replace(/[()]/g, '\\$&')}`) })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Calibration at past origins' })).toBeVisible();
  await page.getByLabel('Forecast model').selectOption('mc:garch');
  await page.getByRole('button', { name: 'Run' }).click();
  await expect(page.getByText('Persistence α+β')).toBeVisible({ timeout: 60000 });
  await expect(page.getByRole('button', { name: new RegExp(`${symbol}.*simulation`) }).first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
