import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const node = (id: string, type: string, label: string, props: object = {}, hop = 1) => ({ id, type, label, props, updated_at: '2026-10-20T20:00:00Z', hop, degree: 1 });
const edge = (src: string, dst: string, type: string, weight: number | null, props: object = {}) => ({ src, dst, type, weight, props, step: 'prices', updated_at: '2026-10-20T20:00:00Z' });

const KO = {
  node: node('stock:KO', 'stock', 'COCA COLA CO', { symbol: 'KO', cik: 21344 }, 0), center: 'stock:KO',
  nodes: [node('stock:KO', 'stock', 'COCA COLA CO', { symbol: 'KO', cik: 21344 }, 0), node('stock:PEP', 'stock', 'PEPSICO INC', { symbol: 'PEP' }),
    node('industry:beverages', 'industry', 'Beverages'), node('etf:SPY', 'etf', 'SPY'),
    node('article:abc', 'article', 'Coca-Cola and Pepsi rally', { url: 'https://example.com/a', sentiment: 0.4 })],
  edges: [edge('stock:KO', 'stock:PEP', 'CORRELATED', 0.81), edge('stock:KO', 'stock:PEP', 'COINTEGRATED', 0.99, { p_value: 0.012, hedge_ratio: 0.8, half_life_days: 6.5 }),
    edge('stock:KO', 'industry:beverages', 'IN_INDUSTRY', 1), edge('stock:KO', 'etf:SPY', 'BETA_TO', 0.62), edge('article:abc', 'stock:KO', 'MENTIONS', 0.4)],
};

test('relationships tab draws the graph, groups links and builds in the background', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  await page.route('**/api/v1/graph/stats', route => route.fulfill({ json: { nodes: { stock: 2 }, edges: { CORRELATED: 1 }, updated_at: '2026-10-20T20:00:00Z', engine: 'neo4j', location: 'bolt://neo4j:7687' } }));
  let built = false;
  await page.route('**/api/v1/graph/KO?*', route => route.fulfill({ json: built ? KO : { node: null, center: 'stock:KO', nodes: [{ ...KO.nodes[0], props: {} }], edges: [] } }));
  await page.route('**/api/v1/graph/build', route => { built = true; return route.fulfill({ status: 202, json: { id: 'a'.repeat(32), status: 'queued' } }); });
  await page.route(`**/api/v1/graph/jobs/${'a'.repeat(32)}`, route => route.fulfill({ json: { id: 'a'.repeat(32), status: 'succeeded', stage: 'succeeded', error: null } }));

  await page.goto('/data/graph?symbol=KO');
  await expect(page.getByRole('link', { name: 'Relationships', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByText('stock:KO is not in the graph yet.')).toBeVisible();
  await expect(page.getByText(/Neo4j · 2 nodes · 1 links/)).toBeVisible();
  await page.getByRole('button', { name: 'Build / refresh around KO' }).click();

  await expect(page.locator('.results-heading').getByRole('heading', { name: 'COCA COLA CO' })).toBeVisible();
  await expect(page.getByRole('figure', { name: 'Relationship graph around stock:KO' })).toBeVisible();
  await expect(page.locator('.kpi').filter({ hasText: 'Industry' })).toContainText('Beverages');
  const links = page.locator('section.panel').filter({ hasText: 'Grouped by relationship' });
  await expect(links.getByText('Cointegrated pair')).toBeVisible();
  await expect(links.getByText(/half-life 6.5d · hedge 0.8/)).toBeVisible();
  await expect(links.getByText('ρ 0.81')).toBeVisible();
  await links.getByRole('button', { name: 'Coca-Cola and Pepsi rally' }).click();
  await expect(page.getByRole('link', { name: 'Open source ↗' })).toHaveAttribute('href', 'https://example.com/a');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('graph routes pass through the API proxy', async ({ request }) => {
  const catalog = await request.get('/api/v1/graph/catalog');
  expect(catalog.ok()).toBeTruthy();
  expect((await catalog.json()).edge_types).toContain('COINTEGRATED');
  expect((await request.get('/api/v1/graph/AAPL?depth=abc')).status()).toBe(400);
  expect((await request.post('/api/v1/graph/build', { data: { steps: ['astrology'] } })).status()).toBe(400);
});
