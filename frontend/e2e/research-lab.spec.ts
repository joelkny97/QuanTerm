import { test, expect, type APIRequestContext } from '@playwright/test';

function bars(symbol: string, phase: number) {
  return Array.from({ length: 260 }, (_, i) => {
    const date = new Date(Date.UTC(2024, 0, 1) + i * 864e5).toISOString().slice(0, 10);
    const close = 100 + i * 0.05 + 6 * Math.sin(i / 9 + phase) + (i % 7) * 0.3;
    return { symbol, timestamp: date, open: close * 0.998, high: close * 1.01, low: close * 0.99, close, volume: 1000 };
  });
}

async function dataset(request: APIRequestContext, symbol: string, phase: number): Promise<string> {
  const response = await request.post('/api/v1/datasets', { data: { symbol, interval: '1d', backtest_ready: true, rows: bars(symbol, phase) } });
  expect(response.ok()).toBeTruthy();
  return (await response.json()).id;
}

test('research lab evaluates a pipeline, runs statistics and sends a strategy to the backtest lab', async ({ page, request }) => {
  const stamp = Date.now() % 100000;
  const [a, b] = [`LA${stamp}`, `LB${stamp}`];
  const [idA, idB] = [await dataset(request, a, 0), await dataset(request, b, 0.2)];
  await page.goto(`/research?symbols=${a},${b}`);
  await page.getByLabel(`${a} data`).selectOption(idA);
  await page.getByLabel(`${b} data`).selectOption(idB);
  await page.getByLabel('Pipeline template').selectOption({ label: 'Z-score mean reversion' });
  await expect(page.getByLabel('Signal entry')).toHaveValue('cheap');
  await page.getByRole('button', { name: 'Evaluate pipeline' }).click();
  await expect(page.getByRole('heading', { name: 'Forward returns after entries' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('figure', { name: `${a} signal chart` })).toBeVisible();
  await expect(page.getByRole('table', { name: 'Return correlation' })).toContainText(b);
  await page.getByRole('button', { name: b, exact: true }).click();
  await expect(page.getByRole('figure', { name: `${b} signal chart` })).toBeVisible();

  await page.getByLabel('New block operation').selectOption('rsi');
  await page.getByRole('button', { name: 'Add block' }).click();
  await expect(page.getByLabel('Block 4 name')).toHaveValue('rsi');
  await page.getByRole('button', { name: 'Remove rsi' }).click();
  await page.getByLabel('New block operation').selectOption('fundamental');
  await page.getByRole('button', { name: 'Add block' }).click();
  await expect(page.getByLabel('fundamental Metric')).toHaveValue('pe_ttm');
  await page.getByLabel('fundamental Metric').selectOption('roe');
  await expect(page.getByLabel('fundamental Metric')).toHaveValue('roe');
  await page.getByRole('button', { name: 'Remove fundamental' }).click();

  await page.getByRole('button', { name: 'Statistics', exact: true }).click();
  await page.getByLabel('Statistical test').selectOption('cointegration');
  await page.getByRole('button', { name: 'Run test' }).click();
  await expect(page.getByRole('columnheader', { name: 'EG p' })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('figure', { name: `${a} vs ${b} spread` })).toBeVisible();

  await page.getByRole('button', { name: 'Rules builder', exact: true }).click();
  const name = `Lab strategy ${stamp}`;
  await page.getByLabel('Name', { exact: true }).fill(name);
  await page.getByRole('button', { name: 'Save session' }).click();
  await expect(page.getByRole('status')).toContainText('Saved');
  await page.getByRole('button', { name: 'Send to backtest →' }).click();
  await expect(page).toHaveURL(/\/backtest\?strategy=[a-f0-9]{32}/);
  await expect(page.getByRole('combobox', { name: 'Saved strategy', exact: true })).toHaveValue(/[a-f0-9]{32}/);
  await expect(page.getByLabel('Symbol', { exact: true })).toHaveValue(a);
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete', { timeout: 20000 });
  await expect(page.getByRole('heading', { name: `${a} · pipeline` })).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/research');
  await expect(page.getByRole('button', { name: 'Evaluate pipeline' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

function arBars(symbol: string, n = 520) {
  let seed = 42;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 - 0.5; };
  let previous = 0, price = 100;
  return Array.from({ length: n }, (_, i) => {
    previous = 0.35 * previous + random() * 0.02;
    price *= Math.exp(previous);
    const date = new Date(Date.UTC(2023, 0, 2) + i * 864e5).toISOString().slice(0, 10);
    return { symbol, timestamp: date, open: price, high: price * 1.002, low: price * 0.998, close: price, volume: 1000 };
  });
}

test('ML mode trains a validated model and backtests it as a strategy', async ({ page, request }) => {
  const symbol = `ML${Date.now() % 100000}`;
  const created = await request.post('/api/v1/datasets', { data: { symbol, interval: '1d', backtest_ready: true, rows: arBars(symbol) } });
  const datasetId = (await created.json()).id;
  await page.goto(`/research?symbols=${symbol}&datasets=${datasetId}`);
  await page.getByRole('button', { name: 'ML model', exact: true }).click();
  await page.getByLabel('Label horizon').fill('1');
  await page.getByLabel('Model type').selectOption('logistic');
  await page.getByLabel('Signal threshold').fill('0.5');
  await page.getByRole('button', { name: 'Train & validate' }).click();
  await expect(page.getByText('Mean AUC (CV)')).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('heading', { name: 'Cross-validation folds' })).toBeVisible();
  await expect(page.getByRole('table', { name: 'Confusion matrix' })).toBeVisible();
  await expect(page.getByRole('figure', { name: /out-of-sample equity/ })).toBeVisible();
  await page.getByRole('button', { name: 'Score latest bar' }).click();
  await expect(page.getByRole('status')).toContainText(/score 0\.\d{3}/);
  await page.getByRole('button', { name: 'Backtest as strategy →' }).click();
  await expect(page).toHaveURL(/\/backtest\?strategy=/);
  await expect(page.getByLabel('Symbol', { exact: true })).toHaveValue(symbol);
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete', { timeout: 30000 });
  await expect(page.getByRole('heading', { name: `${symbol} · model` })).toBeVisible();
});

test('custom code mode checks, evaluates and backtests an SDK strategy module', async ({ page, request }) => {
  const symbol = `SDK${Date.now() % 100000}`;
  const created = await request.post('/api/v1/datasets', { data: { symbol, interval: '1d', backtest_ready: true, rows: bars(symbol, 0).concat(bars(symbol, 0).map((row, i) => ({ ...row, timestamp: new Date(Date.UTC(2024, 8, 17) + i * 864e5).toISOString().slice(0, 10) }))) } });
  const datasetId = (await created.json()).id;
  await page.goto(`/research?symbols=${symbol}&datasets=${datasetId}`);
  await page.getByRole('button', { name: 'Custom code', exact: true }).click();
  await page.getByLabel('Custom strategy').selectOption('trend_vol_filter:TrendVolFilter');
  await expect(page.getByLabel('Custom strategy')).toHaveValue('trend_vol_filter:TrendVolFilter');
  await page.getByLabel('Parameter slow').fill('60');
  await page.getByRole('button', { name: 'Run contract check' }).click();
  await expect(page.getByRole('heading', { name: 'Contract check passed' })).toBeVisible();
  await expect(page.getByText('past weights are unaffected by future bars')).toBeVisible();
  await page.getByRole('button', { name: 'Evaluate strategy' }).click();
  await expect(page.getByRole('heading', { name: 'Forward returns after entries' })).toBeVisible({ timeout: 30000 });
  await expect(page.getByRole('figure', { name: `${symbol} signal chart` })).toBeVisible();
  await page.getByRole('button', { name: 'Send to backtest →' }).click();
  await expect(page).toHaveURL(/\/backtest\?strategy=/);
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete', { timeout: 30000 });
  await expect(page.getByRole('heading', { name: `${symbol} · custom` })).toBeVisible();
});
