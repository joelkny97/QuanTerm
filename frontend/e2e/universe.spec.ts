import { test, expect, type Page } from '@playwright/test';
import { mockMarkets } from './fixtures';

const node = (id: string, type: string, label: string, props: object = {}, hop = 1) => ({ id, type, label, props, updated_at: '2026-10-20T20:00:00Z', hop, degree: 1 });
const edge = (src: string, dst: string, type: string, weight: number | null, props: object = {}) => ({ src, dst, type, weight, props, step: 'x', updated_at: '2026-10-20T20:00:00Z' });

const APPLE = node('cik:320193', 'company', 'Apple Inc.', { cik: 320193, tickers: ['AAPL'], industry: 'ELECTRONIC COMPUTERS', sector: 'Manufacturing', state_of_incorporation: 'CA',
  fundamentals: { period: 'FY 2026', revenue: 416e9, net_income: 112e9 } }, 0);
const COOK = node('cik:1214156', 'person', 'Timothy D Cook', { cik: 1214156 });
const BERKSHIRE = node('cik:1067983', 'company', 'BERKSHIRE HATHAWAY INC', { cik: 1067983, manager: true, tickers: ['BRK-B'] });
const AAPL = node('ticker:AAPL', 'stock', 'AAPL', { symbol: 'AAPL', exchange: 'Nasdaq' });
const VOO = node('series:S000002839', 'fund', 'Vanguard 500 Index Fund', { net_assets: 1.67e12 });
const NIKE = node('cik:320187', 'company', 'NIKE, Inc.', { tickers: ['NKE'] }, 2);

const ENTITY = {
  uid: 'cik:320193', node: APPLE, identifiers: { cik: ['320193'], cusip: ['037833100'], lei: ['HWUPKR0MPOU8FGXBT394'] },
  relations: [
    { type: 'ISSUED_BY', direction: 'in', count: 1, items: [{ node: AAPL, weight: 1, props: {}, step: 'identity', updated_at: '' }] },
    { type: 'OFFICER_OF', direction: 'in', count: 1, items: [{ node: COOK, weight: 3e6, props: { title: 'Executive Chair', owned_shares: 3_237_843, sold_value_12m: 63_845_841 }, step: 'insiders', updated_at: '' }] },
    { type: 'DIRECTOR_OF', direction: 'in', count: 1, items: [{ node: COOK, weight: 3e6, props: { title: 'Executive Chair' }, step: 'insiders', updated_at: '' }] },
    { type: 'HOLDS', direction: 'in', count: 1, items: [{ node: BERKSHIRE, weight: 0.2204, props: { value: 65.95e9 }, step: 'managers', updated_at: '' }] },
    { type: 'FUND_HOLDS', direction: 'in', count: 1, items: [{ node: VOO, weight: 0.07, props: { value: 117e9 }, step: 'funds', updated_at: '' }] },
  ],
};
const GRAPH = { node: APPLE, center: 'cik:320193', nodes: [APPLE, AAPL, COOK, BERKSHIRE, VOO],
  edges: [edge('ticker:AAPL', 'cik:320193', 'ISSUED_BY', 1), edge('cik:1214156', 'cik:320193', 'OFFICER_OF', 3e6, { title: 'Executive Chair' }),
    edge('cik:1067983', 'cik:320193', 'HOLDS', 0.22, { value: 65.95e9 }), edge('series:S000002839', 'cik:320193', 'FUND_HOLDS', 0.07, { value: 117e9 })] };

async function mockUniverse(page: Page) {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  await page.route('**/api/v1/universe/stats', route => route.fulfill({ json: { nodes: { company: 8000, person: 40 }, edges: { HOLDS: 900 }, aliases: 28600, updated_at: null, engine: 'kuzu', location: 'x' } }));
  await page.route('**/api/v1/universe/search?*', route => route.fulfill({ json: { exact: null, results: [APPLE, AAPL] } }));
  await page.route('**/api/v1/universe/entity/**', route => route.fulfill({ json: ENTITY }));
  await page.route('**/api/v1/universe/graph/cik%3A320193?*', route => route.fulfill({ json: GRAPH }));
  await page.route('**/api/v1/universe/graph/cik%3A1214156?*', route => route.fulfill({ json: { node: COOK, center: 'cik:1214156', nodes: [COOK, APPLE, NIKE],
    edges: [edge('cik:1214156', 'cik:320193', 'OFFICER_OF', 3e6), edge('cik:1214156', 'cik:320187', 'DIRECTOR_OF', 1000)] } }));
}

test('universe: search, entity profile, grouped relationships and an interactive graph', async ({ page }) => {
  await mockUniverse(page);
  await page.goto('/universe');
  await expect(page.getByRole('link', { name: 'Universe' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByText(/28.6K identifiers/)).toBeVisible();
  await page.getByLabel('Search').fill('apple');
  await page.getByRole('option').filter({ hasText: 'Apple Inc.' }).getByRole('button').click();
  await expect(page).toHaveURL(/\/universe\?id=cik%3A320193/);

  await expect(page.locator('.entity-heading').getByRole('heading', { name: 'Apple Inc.' })).toBeVisible();
  await expect(page.locator('.identifiers')).toContainText('CUSIP 037833100');
  await expect(page.locator('.kpi').filter({ hasText: 'Revenue' })).toContainText('$416B');
  await expect(page.locator('.kpi').filter({ hasText: 'Holders' })).toContainText('1 13F managers · 1 funds tracked');

  const graph = page.locator('svg.graph-surface');
  await expect(graph).toHaveAccessibleName(/Relationship graph around Apple Inc.: 5 nodes, 4 links/);
  const zoom = page.locator('.graph-zoom');
  const before = await zoom.textContent();
  await page.getByRole('button', { name: 'Zoom in' }).click();
  await expect(zoom).not.toHaveText(before!);
  await page.locator('.graph-frame').focus();
  await page.keyboard.press('0');
  await expect(zoom).toHaveText(before!);
  await page.getByRole('button', { name: 'Labels: auto' }).click();
  await expect(page.getByRole('button', { name: 'Labels: all' })).toBeVisible();

  const legend = page.getByRole('group', { name: 'Show or hide node kinds' });
  await legend.getByRole('button', { name: 'People' }).click();
  await expect(graph).toHaveAccessibleName(/4 nodes, 3 links/);
  await legend.getByRole('button', { name: 'People' }).click();

  await page.locator('.graph-node').filter({ hasText: 'Timothy D Cook' }).dispatchEvent('dblclick');
  await expect(graph).toHaveAccessibleName(/6 nodes, 5 links/);
  await expect(page.locator('.graph-node').filter({ hasText: 'NIKE, Inc.' })).toHaveCount(1);

  await page.getByRole('group', { name: 'Relationship sections' }).getByRole('button', { name: 'People' }).click();
  await expect(page.locator('.relation-group').filter({ hasText: 'Officers' })).toContainText('Executive Chair · 3.2M shares · sold $63.8M');
  await page.getByRole('group', { name: 'Relationship sections' }).getByRole('button', { name: 'Ownership' }).click();
  await expect(page.locator('.relation-group').filter({ hasText: 'Institutional holders (13F)' })).toContainText('$66.0B · 22.04% of portfolio');
  await expect(page.locator('.relation-group').filter({ hasText: 'Held by funds' })).toContainText('Vanguard 500 Index Fund');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('universe: a symbol that is not built yet can be built from the page', async ({ page }) => {
  await mockUniverse(page);
  let built = false;
  await page.unroute('**/api/v1/universe/entity/**');
  await page.route('**/api/v1/universe/entity/**', route => built ? route.fulfill({ json: ENTITY }) : route.fulfill({ status: 404, json: { error: 'KO is not in the universe yet; build it first' } }));
  await page.route('**/api/v1/universe/build', route => { built = true; return route.fulfill({ status: 202, json: { id: 'b'.repeat(32), status: 'queued' } }); });
  await page.route(`**/api/v1/universe/jobs/${'b'.repeat(32)}`, route => route.fulfill({ json: { id: 'b'.repeat(32), status: 'succeeded', stage: 'succeeded', error: null } }));
  await page.goto('/universe?q=KO');
  await expect(page.getByText('KO is not in the universe yet.')).toBeVisible();
  await page.getByRole('button', { name: 'Build / refresh around KO' }).click();
  await expect(page.locator('.entity-heading').getByRole('heading', { name: 'Apple Inc.' })).toBeVisible();
});

test('universe routes pass through the API proxy', async ({ request }) => {
  const catalog = await request.get('/api/v1/universe/catalog');
  expect(catalog.ok()).toBeTruthy();
  expect((await catalog.json()).identifiers).toContain('cusip');
  expect((await request.get('/api/v1/universe/graph/cik:320193?depth=abc')).status()).toBe(400);
  expect((await request.post('/api/v1/universe/build', { data: { steps: ['astrology'] } })).status()).toBe(400);
});
