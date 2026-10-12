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

test('corporate actions prevent backtesting and fetch failures stay visible on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/v1/data/history', route => route.fulfill({ json: { ...dataset, backtest_ready: false, validation_error: 'Corporate actions require accounting.' } }));
  await page.goto('/data/historical');
  await page.getByRole('button', { name: 'Fetch historical data' }).click();
  await expect(page.getByRole('button', { name: 'Use in backtest' })).toBeDisabled();
  await expect(page.getByText('Corporate actions require accounting.')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.route('**/api/v1/data/history', route => route.fulfill({ status: 502, json: { error: 'Yahoo data request failed.' } }));
  await page.getByRole('button', { name: 'Fetch historical data' }).click();
  await expect(page.getByText('Yahoo data request failed.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use in backtest' })).toHaveCount(0);
});
