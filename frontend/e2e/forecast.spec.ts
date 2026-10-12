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
