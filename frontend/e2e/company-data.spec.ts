import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const statements = {
  symbol: 'ACME', name: 'Acme Corp', source: 'sec', cik: 42, currency: 'USD', period: 'Q',
  ends: ['2024-09-28', '2024-06-29'], labels: ['Q4 2024', 'Q3 2024'], filed: ['2024-11-01', '2024-08-01'],
  metrics: { revenue: [117e9, 102e9], eps_diluted: [2.1, 2.0], equity: [500e9, 480e9] },
  derived: { revenue: [true, false], eps_diluted: [true, false], equity: [false, false] },
  catalog: [
    { key: 'revenue', label: 'Revenue', unit: 'USD', kind: 'flow', statement: 'income' },
    { key: 'eps_diluted', label: 'EPS (diluted)', unit: 'USD/shares', kind: 'flow', statement: 'per_share' },
    { key: 'equity', label: "Shareholders' equity", unit: 'USD', kind: 'stock', statement: 'balance' },
  ],
  notes: ['SEC EDGAR XBRL filings; values are usable from the day after they were filed'],
};
const daily = {
  symbol: 'ACME', source: 'sec', currency_mismatch: false, dates: ['2024-11-01', '2024-11-04'], close: [200, 210],
  series: { market_cap: [2e12, 2.1e12], pe_ttm: [null, 25.4], earnings_yield: [null, 0.0394], ps_ttm: [null, 5.1], pb: [null, 4.2], revenue_growth_yoy: [null, 0.08], net_margin: [null, 0.24] },
  ratios: {},
};
const events = {
  symbol: 'ACME', name: 'Acme Corp', profile: { sicDescription: 'Widgets' }, count: 3, upcoming: null, notes: ['times are SEC acceptance times'],
  events: [
    { symbol: 'ACME', type: 'earnings', label: 'Results of operations (earnings release)', timestamp: '2024-10-31T20:30:00+00:00', session: '2024-11-01', timing: 'after_close', form: '8-K', url: 'https://www.sec.gov/x.htm', source: 'sec', eps_reported: 2.1, revenue_reported: 117e9 },
    { symbol: 'ACME', type: 'dividend', label: 'Dividend 0.5000 per share (ex-date)', timestamp: '2024-08-09T13:30:00+00:00', session: '2024-08-09', timing: 'before_open', form: null, url: null, source: 'prices', dividend: 0.5 },
    { symbol: 'ACME', type: 'management_change', label: 'Director or officer change', timestamp: '2024-08-09T12:00:00+00:00', session: '2024-08-09', timing: 'before_open', form: '8-K', url: 'https://www.sec.gov/y.htm', source: 'sec' },
  ],
};

test.beforeEach(async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
});

test('fundamentals show statements, derived quarters and point-in-time valuation', async ({ page }) => {
  await page.route('**/api/v1/fundamentals/ACME?*', route => route.fulfill({ json: statements }));
  await page.route('**/api/v1/fundamentals/ACME/daily*', route => route.fulfill({ json: daily }));
  await page.goto('/data/fundamentals?symbol=ACME');
  await expect(page.getByRole('link', { name: 'Fundamentals', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: 'Load fundamentals' }).click();
  await expect(page.getByRole('heading', { name: 'ACME · Acme Corp' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '117.00B*' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '2.10*' })).toBeVisible();
  await expect(page.locator('.kpi').filter({ hasText: 'P/E (TTM)' })).toContainText('25.4');
  await expect(page.getByRole('figure', { name: 'ACME P/E (TTM)' })).toBeVisible();
});

test('fundamentals explain missing SEC configuration', async ({ page }) => {
  await page.route('**/api/v1/fundamentals/ACME?*', route => route.fulfill({ status: 503, json: { error: 'SEC EDGAR requires a contact: set QUANTERM_SEC_USER_AGENT' } }));
  await page.goto('/data/fundamentals?symbol=ACME');
  await page.getByRole('button', { name: 'Load fundamentals' }).click();
  await expect(page.getByText('QUANTERM_SEC_USER_AGENT')).toBeVisible();
});

test('events list earnings with timing and run a reaction study', async ({ page }) => {
  let requested = '';
  await page.route('**/api/v1/events/ACME?*', route => { requested = route.request().url(); return route.fulfill({ json: events }); });
  await page.route('**/api/v1/events/study', route => route.fulfill({ json: { all: { offsets: [-1, 0, 1], count: 12, abnormal: true, mean_car: [0, 0.03, 0.035], median_car: [0, 0.02, 0.03], day0_mean: 0.03, day0_abs_mean: 0.05, day0_t: 2.4, post_drift: 0.005, positive_share: 0.66 } } }));
  await page.goto('/data/events?symbol=ACME');
  await page.getByLabel('Show').selectOption('earnings');
  await page.getByRole('button', { name: 'Load events' }).click();
  expect(requested).toContain('types=earnings');
  await expect(page.getByRole('heading', { name: 'ACME · Acme Corp · 3 events' })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'EPS 2.10 · revenue 117.00B' })).toBeVisible();
  await expect(page.getByRole('cell', { name: 'After close' })).toBeVisible();
  const submitted = page.waitForRequest(request => request.url().endsWith('/api/v1/events/study'));
  await page.getByRole('button', { name: 'Run study' }).click();
  expect((await submitted).postDataJSON()).toMatchObject({ symbol: 'ACME', type: 'earnings', benchmark: 'SPY' });
  await expect(page.getByText('Day-0 t-stat 2.40')).toBeVisible();
  await expect(page.getByRole('figure', { name: 'ACME cumulative return around earnings' })).toBeVisible();
});

test('command bar opens company data for a symbol', async ({ page }) => {
  await page.goto('/');
  const bar = page.getByRole('combobox').first();
  await bar.fill('FA MSFT');
  await expect(page.getByRole('option', { name: /MSFT fundamentals/ })).toBeVisible();
  await bar.fill('EVT MSFT');
  await expect(page.getByRole('option', { name: /MSFT events & earnings/ })).toBeVisible();
});

test('company data routes pass through the API proxy to the Python service', async ({ page, request }) => {
  // Unmocked: the proxy must forward these routes (an unknown route returns "Unknown research endpoint").
  const catalog = await request.get('/api/v1/fundamentals/catalog');
  expect(catalog.ok()).toBeTruthy();
  expect((await catalog.json()).ratios.map((ratio: { key: string }) => ratio.key)).toContain('pe_ttm');
  expect((await request.get('/api/v1/data/cache')).ok()).toBeTruthy();
  // The test server has no SEC contact configured, so these reach Python and explain the setting.
  for (const response of [
    await request.get('/api/v1/fundamentals/AAPL?period=Q&source=sec'),
    await request.get('/api/v1/fundamentals/AAPL/daily?source=sec'),
    await request.get('/api/v1/events/AAPL'),
    await request.post('/api/v1/events/study', { data: { symbol: 'AAPL', type: 'earnings' } }),
  ]) {
    expect(response.status()).toBe(503);
    expect((await response.json()).configure).toBe('QUANTERM_SEC_USER_AGENT');
  }
  await page.goto('/data/fundamentals?symbol=AAPL');
  await page.getByLabel('Source').selectOption('sec');
  await page.getByRole('button', { name: 'Load fundamentals' }).click();
  await expect(page.getByText(/SEC EDGAR requires a contact.*Settings → Data sources/)).toBeVisible();
});
