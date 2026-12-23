import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const report = {
  kind: 'portfolio',
  manifest: { request: {}, strategy_label: 'Momentum: top N by trailing return', benchmark: 'SPY buy and hold', sessions: 3, data: [{ symbol: 'AAA', source: 'test', bars: 3 }],
    assumptions: ['the universe is fixed for the whole run: if it was picked with hindsight, results carry survivorship bias'] },
  metrics: { total_return: 0.25, sharpe: 1.1, max_drawdown: 0.1, annualized_volatility: 0.2, turnover: 3.2, fees_paid: 12, rebalances: 2 },
  benchmark_metrics: { total_return: 0.1, sharpe: 0.8, max_drawdown: 0.12, annualized_volatility: 0.15 },
  curves: { timestamps: ['2024-01-02', '2024-01-03', '2024-01-04'], equity: [100000, 110000, 125000], benchmark_equity: [100000, 105000, 110000], drawdown: [0, 0, 0] },
  holdings: [{ timestamp: '2024-01-04', weights: { AAA: 0.6, BBB: 0.4 }, cash: 0 }],
  fills: [{ timestamp: '2024-01-03', symbol: 'AAA', quantity: 100, price: 50, fee: 2.5, position_after: 100 }], fill_count: 1,
  contributions: [{ symbol: 'AAA', pnl: 20000 }, { symbol: 'BBB', pnl: 5000 }], latest_weights: { AAA: 0.6, BBB: 0.4 },
};

test.beforeEach(async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('portfolio backtest submits the universe and shows weights, attribution and bias warning', async ({ page }) => {
  let submitted: Record<string, unknown> = {};
  await page.route('**/api/v1/research/portfolio', route => { submitted = route.request().postDataJSON(); return route.fulfill({ status: 202, json: { id: 'e'.repeat(32), status: 'queued' } }); });
  await page.route('**/api/v1/research/jobs/*', route => route.fulfill({ json: { id: 'e'.repeat(32), status: 'succeeded', result: report } }));
  await page.goto('/backtest');
  await page.getByRole('link', { name: 'Portfolio backtest →' }).click();
  await expect(page).toHaveURL('/backtest/portfolio');
  await page.getByLabel('Universe').fill('aaa, bbb ccc');
  await page.getByLabel('Parameter top_n').fill('2');
  await page.getByLabel('Rebalance').selectOption('weekly');
  await page.getByRole('button', { name: 'Run portfolio backtest' }).click();
  await expect(page.getByRole('status')).toHaveText('Run complete');
  expect(submitted).toMatchObject({ universe: ['AAA', 'BBB', 'CCC'], rebalance: 'weekly', benchmark: 'SPY', strategy: { kind: 'momentum', params: { top_n: 2 } } });
  await expect(page.getByRole('figure', { name: 'Portfolio equity' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '60.0%' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '$20,000.00' })).toBeVisible();
  let armed: Record<string, unknown> = {};
  await page.route('**/api/v1/signals/armed', route => { armed = route.request().postDataJSON(); return route.fulfill({ status: 201, json: { id: 'f'.repeat(32), name: 'Momentum · 3 names', latest: { action: 'rebalance' } } }); });
  await page.getByRole('button', { name: 'Arm live' }).click();
  await expect(page.getByText(/armed · latest: rebalance/)).toBeVisible();
  expect(armed).toMatchObject({ portfolio: { universe: ['AAA', 'BBB', 'CCC'], rebalance: 'weekly' } });
  await expect(page.getByRole('link', { name: 'Optimize on frontier →' })).toHaveAttribute('href', /^\/research\?mode=portfolio&symbols=AAA%2CBBB%2CCCC&start=\d{4}-\d{2}-\d{2}&end=\d{4}-\d{2}-\d{2}&weights=AAA%3A0\.6%2CBBB%3A0\.4$/);
  await page.getByText('Assumptions & data').click();
  await expect(page.getByText(/survivorship bias/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('portfolio routes pass through the API proxy', async ({ request }) => {
  const catalog = await request.get('/api/v1/research/portfolio/catalog');
  expect(catalog.ok()).toBeTruthy();
  const body = await catalog.json();
  expect(body.builtins.map((item: { kind: string }) => item.kind)).toContain('momentum');
  expect(body.modules.map((item: { key: string }) => item.key)).toContain('value_momentum:ValueMomentum');
  expect((await request.post('/api/v1/research/portfolio', { data: { universe: ['AAA'] } })).status()).toBe(400);
});
