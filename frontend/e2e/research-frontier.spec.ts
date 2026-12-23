import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const holdout = (sharpe: number) => ({ total_return: 0.08, annual_return: 0.1, volatility: 0.15, sharpe, max_drawdown: -0.09 });
const portfolio = (label: string, weights: Record<string, number>, ret: number, vol: number, sharpe: number) =>
  ({ label, expected_return: ret, volatility: vol, sharpe, weights, risk_share: Object.fromEntries(Object.entries(weights).map(([s, w]) => [s, w])), holdout: holdout(sharpe - 0.4) });
const result = {
  kind: 'frontier', universe: ['AAA', 'BBB', 'CCC'],
  window: { estimation: ['2023-01-03', '2025-03-31'], sessions: 560, holdout: ['2025-04-01', '2025-12-31'], holdout_sessions: 190 },
  settings: { returns: 'shrunk', covariance: 'ledoit_wolf', allow_short: false, min_weight: 0, max_weight: 1, risk_free: 0.04, points: 30, holdout_fraction: 0.25, simulations: 5000, seed: 7 },
  estimates: { mean_shrinkage: 0.35, covariance_shrinkage: 0.04, correlation: [[1, 0.3, 0.1], [0.3, 1, 0.2], [0.1, 0.2, 1]] },
  assets: [{ symbol: 'AAA', expected_return: 0.18, volatility: 0.3, sharpe: 0.47 }, { symbol: 'BBB', expected_return: 0.1, volatility: 0.18, sharpe: 0.33 }, { symbol: 'CCC', expected_return: 0.07, volatility: 0.12, sharpe: 0.25 }],
  random: { count: 5000, plotted: 4, seed: 7, volatility: [0.14, 0.16, 0.2, 0.25], expected_return: [0.09, 0.11, 0.13, 0.15], sharpe: [0.36, 0.44, 0.45, 0.44], sharpe_range: [0.3, 0.52] },
  frontier: [{ expected_return: 0.085, volatility: 0.11, sharpe: 0.41 }, { expected_return: 0.12, volatility: 0.15, sharpe: 0.53 }, { expected_return: 0.18, volatility: 0.3, sharpe: 0.47 }],
  portfolios: {
    max_sharpe: portfolio('Maximum Sharpe', { AAA: 0.45, BBB: 0.3, CCC: 0.25 }, 0.12, 0.15, 0.53),
    min_variance: portfolio('Minimum variance', { BBB: 0.3, CCC: 0.7 }, 0.085, 0.11, 0.41),
    equal_weight: portfolio('Equal weight', { AAA: 1 / 3, BBB: 1 / 3, CCC: 1 / 3 }, 0.117, 0.16, 0.48),
    best_random: portfolio('Best random draw', { AAA: 0.4, BBB: 0.35, CCC: 0.25 }, 0.118, 0.152, 0.52),
    current: portfolio('Your portfolio', { AAA: 0.6, BBB: 0.4 }, 0.15, 0.22, 0.5),
  },
  capital_market_line: { risk_free: 0.04, slope: 0.53 },
  provenance: ['AAA', 'BBB', 'CCC'].map(symbol => ({ symbol, bars: 750, first: '2023-01-03', last: '2025-12-31', source: 'yahoo_daily', stale: false, refreshed: symbol === 'BBB', lag_sessions: 0 })),
  notes: ['on the holdout, equal weight beat the maximum-Sharpe portfolio: the estimated returns did not persist'],
};

test.beforeEach(async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('portfolio mode runs the frontier on the lab instruments and compares your weights', async ({ page }) => {
  let submitted: Record<string, unknown> = {};
  await page.route('**/api/v1/research/frontier', route => { submitted = route.request().postDataJSON(); return route.fulfill({ status: 202, json: { id: 'd'.repeat(32), status: 'queued' } }); });
  await page.route('**/api/v1/research/jobs/*', route => route.fulfill({ json: { id: 'd'.repeat(32), status: 'succeeded', progress: 1, result } }));
  // Arrive the way a finished portfolio backtest links here.
  await page.goto('/research?mode=portfolio&symbols=AAA,BBB,CCC&start=2023-01-01&end=2025-12-31&weights=AAA:0.6,BBB:0.4');
  await expect(page.getByRole('button', { name: 'Portfolio', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('Your portfolio weights')).toHaveValue('AAA:60%, BBB:40%');
  await page.getByLabel('Random portfolios').fill('3000');
  await page.getByLabel('Max weight').fill('60');
  await page.getByRole('button', { name: 'Run frontier' }).click();
  await expect(page.getByRole('figure', { name: 'Efficient frontier and random portfolios' }).locator('svg.highcharts-root')).toBeVisible();
  expect(submitted).toMatchObject({ instruments: [{ symbol: 'AAA' }, { symbol: 'BBB' }, { symbol: 'CCC' }], start: '2023-01-01', end: '2025-12-31',
    simulations: 3000, max_weight: 0.6, risk_free: 0.04, current_weights: { AAA: 0.6, BBB: 0.4 } });
  const chart = page.getByRole('figure', { name: 'Efficient frontier and random portfolios' });
  await expect(chart.locator('.highcharts-legend')).toContainText('Efficient frontier');
  await expect(chart.locator('.highcharts-legend')).toContainText('Your portfolio');
  await expect(chart.locator('.highcharts-coloraxis')).toHaveCount(1);
  await expect(page.getByText('Max-Sharpe ratio')).toBeVisible();
  await expect(page.getByRole('cell', { name: 'Your portfolio' }).first()).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'Holdout Sharpe' })).toBeVisible();
  await expect(page.getByText(/equal weight beat the maximum-Sharpe portfolio/)).toBeVisible();
  await expect(page.getByRole('cell', { name: 'yahoo_daily · refetched' })).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export weights' }).click();
  expect((await download).suggestedFilename()).toMatch(/^frontier-AAA-BBB-CCC\.json$/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('weights outside the instruments are caught before submitting', async ({ page }) => {
  await page.goto('/research?mode=portfolio&symbols=AAA,BBB');
  await page.getByLabel('Your portfolio weights').fill('ZZZ:100%');
  await page.getByRole('button', { name: 'Run frontier' }).click();
  await expect(page.getByText(/name ZZZ, which is not in the instruments/)).toBeVisible();
});

test('frontier routes pass through the API proxy', async ({ request }) => {
  const catalog = await request.get('/api/v1/research/frontier/catalog');
  expect(catalog.ok()).toBeTruthy();
  expect((await catalog.json()).covariance).toContain('ledoit_wolf');
  expect((await request.post('/api/v1/research/frontier', { data: { instruments: ['AAA'] } })).status()).toBe(400);
});
