import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';
import { parseMarketData, SAMPLE_CSV } from '../lib/data';

const rows = parseMarketData(SAMPLE_CSV.replaceAll('DEMO', 'AMZN'));
const dataset = {
  symbol: 'AMZN', provider: 'Yahoo Finance', interval: '1d',
  start: '2023-01-01', end: '2025-12-31', fetched_at: '2026-01-13T18:00:00Z',
  rows, bar_count: rows.length, excluded_incomplete: 1,
  latest: { row: { ...rows.at(-1), timestamp: '2026-01-13', close: 105 }, complete: false },
  backtest_ready: true, validation_error: null, assumptions: ['Fixture for UI behavior; not live provider prices.'],
};

test.beforeEach(async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('historical fetch previews a Highcharts chart and transfers data into a Python backtest', async ({ page }) => {
  await page.route('**/api/v1/data/history', route => route.fulfill({ json: dataset }));
  await page.goto('/');
  await page.getByRole('link', { name: 'Data', exact: true }).click();
  await expect(page.getByRole('link', { name: 'Historical', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: 'Fetch historical data' }).click();
  await expect(page.getByRole('heading', { name: 'AMZN · 6 completed daily bars' })).toBeVisible();
  await expect(page.getByRole('figure', { name: 'AMZN OHLCV candlesticks' })).toBeVisible();
  await expect(page.getByRole('figure', { name: 'AMZN OHLCV candlesticks' }).locator('svg.highcharts-root')).toBeVisible();
  const stock = page.getByRole('figure', { name: 'AMZN OHLCV candlesticks' });
  await expect(stock.locator('.highcharts-candlestick-series.highcharts-series .highcharts-point')).toHaveCount(rows.length);
  await expect(stock.locator('.highcharts-column-series.highcharts-series .highcharts-point')).toHaveCount(rows.length);
  await expect(stock.locator('.highcharts-navigator')).toBeVisible();
  await page.screenshot({ path: '/private/tmp/quanterm-historical.png', fullPage: true });
  await page.getByRole('button', { name: 'Use in backtest' }).click();
  await expect(page).toHaveURL('/backtest');
  await expect(page.getByLabel('Symbol', { exact: true })).toHaveValue('AMZN');
  const submitted = page.waitForRequest(request => request.url().endsWith('/api/v1/backtests/jobs'));
  await page.getByRole('button', { name: 'Run backtest' }).click();
  expect((await submitted).postDataJSON().rows).toEqual(rows);
  await expect(page.getByRole('status')).toHaveText('Run complete');
  await expect(page.getByRole('heading', { name: 'AMZN · Moving-average trend' })).toBeVisible();
});

test('live daily data stops polling and transfers completed bars to the backtest lab', async ({ page }) => {
  let requests = 0;
  await page.clock.install();
  await page.route('**/api/v1/data/live', route => { requests++; return route.fulfill({ json: dataset }); });
  await page.goto('/data/live');
  await expect(page.getByRole('link', { name: 'Live daily', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('main')).toHaveCount(1);
  await page.getByRole('button', { name: 'Start live updates' }).click();
  await expect(page.getByText('Forming · excluded')).toBeVisible();
  await expect(page.getByRole('status')).toContainText('Live updates active');
  await page.clock.runFor(31000);
  await expect.poll(() => requests).toBe(2);
  await expect(page.getByRole('status')).toContainText('Live updates active');
  await page.getByRole('button', { name: 'Stop updates' }).click();
  const stoppedRequests = requests;
  await page.clock.runFor(31000);
  expect(requests).toBe(stoppedRequests);
  await page.getByRole('button', { name: 'Use in backtest' }).click();
  await expect(page).toHaveURL('/backtest');
  await expect(page.getByLabel('Symbol',{exact:true})).toHaveValue('AMZN');
  await expect(page.getByText('6 daily bars · CSV / JSON')).toBeVisible();
});

test('validation errors prevent backtesting and fetch failures stay visible on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/v1/data/history', route => route.fulfill({ json: { ...dataset, backtest_ready: false, validation_error: 'OHLC prices are outside the high/low range.' } }));
  await page.goto('/data/historical');
  await page.getByRole('button', { name: 'Fetch historical data' }).click();
  await expect(page.getByRole('button', { name: 'Use in backtest' })).toBeDisabled();
  await expect(page.getByText('OHLC prices are outside the high/low range.')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.route('**/api/v1/data/history', route => route.fulfill({ status: 502, json: { error: 'Yahoo data request failed.' } }));
  await page.getByRole('button', { name: 'Fetch historical data' }).click();
  await expect(page.getByText('Yahoo data request failed.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use in backtest' })).toHaveCount(0);
});

test('long histories show quality and corporate actions and backtest from the saved dataset', async ({ page }) => {
  const long = Array.from({ length: 2500 }, (_, index) => ({ ...rows[index % rows.length], timestamp: new Date(Date.UTC(2015, 0, 1) + index * 86400000).toISOString().slice(0, 10) }));
  const history = {
    ...dataset, id: 'a'.repeat(32), rows: long, bar_count: long.length, cached: true,
    quality: { passed: true, issues: [{ code: 'gap', severity: 'warning', message: 'gaps longer than 5 calendar days', count: 1, sessions: ['2001-09-17'] }],
      stats: { rows: long.length, first: '2015-01-01', last: '2021-11-04', basis: 'split_adjusted', dividends: 2, splits: 1, reconciliation: { checked: 2500, max_error: 1e-7, session: null } } },
    corporate_actions: { basis: 'split_adjusted', dividends: 2, splits: 1, actions: [{ session: '2020-08-31', split_ratio: 4 }, { session: '2020-11-06', dividend: 0.205 }] },
  };
  await page.route('**/api/v1/data/history', route => route.fulfill({ json: history }));
  await page.goto('/data/historical');
  await page.getByRole('button', { name: 'Fetch historical data' }).click();
  const panel = page.locator('section.panel').filter({ hasText: 'Data quality & corporate actions' });
  await expect(panel.getByText('Checks passed')).toBeVisible();
  await expect(panel.getByText('gaps longer than 5 calendar days')).toBeVisible();
  await expect(panel.getByRole('cell', { name: '4:1' })).toBeVisible();
  await expect(page.getByText('From local cache')).toBeVisible();
  await page.getByRole('button', { name: 'Use in backtest' }).click();
  await expect(page).toHaveURL('/backtest');
  await expect(page.getByText('2500 daily bars · saved dataset')).toBeVisible();
  await page.getByLabel('Prices').selectOption('raw');
  await expect(page.getByText('Real prices; splits rescale shares and dividends are paid in cash.')).toBeVisible();
  const submitted = page.waitForRequest(request => request.url().endsWith('/api/v1/backtests/jobs'));
  await page.getByRole('button', { name: 'Run backtest' }).click();
  const body = (await submitted).postDataJSON();
  expect(body.dataset_id).toBe('a'.repeat(32));
  expect(body.rows).toBeUndefined();
  expect(body.config.adjustment).toBe('raw');
});

test('backtesting a symbol without loaded data fetches its history first', async ({ page }) => {
  let fetched: Record<string, unknown> = {};
  await page.route('**/api/v1/data/history', async route => {
    fetched = route.request().postDataJSON();
    await route.fulfill({ json: { ...dataset, id: 'b'.repeat(32), symbol: 'MSFT', rows: rows.map(row => ({ ...row, symbol: 'MSFT' })) } });
  });
  await page.goto('/backtest');
  await page.getByLabel('Symbol', { exact: true }).fill('MSFT');
  await expect(page.getByRole('note')).toContainText('The loaded data is DEMO');
  const submitted = page.waitForRequest(request => request.url().endsWith('/api/v1/backtests/jobs'));
  await page.getByRole('button', { name: 'Fetch MSFT & run backtest' }).click();
  const body = (await submitted).postDataJSON();
  expect(fetched).toMatchObject({ symbol: 'MSFT', interval: '1d' });
  expect(body.dataset_id).toBe('b'.repeat(32));
  expect(body.config.symbol).toBe('MSFT');
  await expect(page.getByText('6 daily bars · saved dataset')).toBeVisible();
});

test('short selling is opt-in on the backtest page', async ({ page }) => {
  await page.goto('/backtest');
  await expect(page.getByText('USD · Long-only · Daily bars')).toBeVisible();
  await page.getByLabel('Allow short selling').check();
  await page.getByLabel('Borrow cost').fill('300');
  await expect(page.getByText('USD · Long / short · Daily bars')).toBeVisible();
  const submitted = page.waitForRequest(request => request.url().endsWith('/api/v1/backtests/jobs'));
  await page.getByRole('button', { name: 'Run backtest' }).click();
  expect((await submitted).postDataJSON().config).toMatchObject({ allow_short: true, borrow_bps: 300 });
  await expect(page.getByRole('status')).toHaveText('Run complete');
});
