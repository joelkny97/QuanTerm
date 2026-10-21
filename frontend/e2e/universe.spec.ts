import { test, expect, type Page } from '@playwright/test';
import { mockMarkets } from './fixtures';

let ridCounter = 0;
const node = (id: string, type: string, label: string, props: object = {}, hop = 1) => ({ id, type, label, props, updated_at: '2026-10-20T20:00:00Z', hop, degree: 1 });
const edge = (src: string, dst: string, type: string, family: string, weight: number | null, props: object = {}) =>
  ({ rid: (ridCounter += 1).toString(16).padStart(16, '0'), src, dst, type, family, weight, props, step: 'x', updated_at: '2026-10-20T20:00:00Z' });
const item = (target: ReturnType<typeof node>, rid: string, weight: number | null, props: object) => ({ rid, node: target, weight, props, step: 'x', updated_at: '' });

const APPLE = node('cik:320193', 'company', 'Apple Inc.', { cik: 320193, tickers: ['AAPL'], industry: 'Electronic Computers', sector: 'Manufacturing', incorporation: 'CA',
  fundamentals: { period: 'FY 2026', revenue: 416e9, net_income: 112e9 } }, 0);
const COOK = node('cik:1214156', 'person', 'Tim Cook', { cik: 1214156 });
const LEVINSON = node('person:320193:art-levinson', 'person', 'Art Levinson', { age: 75 });
const TERNUS = node('person:320193:john-ternus', 'person', 'John Ternus', {});
const BERKSHIRE = node('cik:1067983', 'company', 'BERKSHIRE HATHAWAY INC', { cik: 1067983, manager: true, tickers: ['BRK-B'] });
const AAPL = node('ticker:AAPL', 'stock', 'AAPL', { symbol: 'AAPL', exchange: 'Nasdaq' });
const VOO = node('series:S000002839', 'fund', 'Vanguard 500 Index Fund', { net_assets: 1.67e12 });
const CRUS = node('cik:772406', 'company', 'CIRRUS LOGIC, INC.', { tickers: ['CRUS'] });
const TSMC = node('cik:1046179', 'company', 'TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD', {}, 2);
const NIKE = node('cik:320187', 'company', 'NIKE, Inc.', { tickers: ['NKE'] }, 2);
const RID = 'c4d83b2997d58ab0';

const ENTITY = {
  uid: 'cik:320193', node: APPLE, identifiers: { cik: ['320193'], cusip: ['037833100'], lei: ['HWUPKR0MPOU8FGXBT394'] },
  relations: [
    { type: 'ISSUED_BY', direction: 'in', family: 'structure', title: 'Listed securities', count: 1, items: [item(AAPL, 'a1a1a1a1a1a1a1a1', 1, { confidence: 'high' })] },
    { type: 'BOARD_MEMBER_OF', direction: 'in', family: 'leadership', title: 'Board of directors', count: 2, items: [
      item(COOK, 'b1b1b1b1b1b1b1b1', 3e6, { role: 'chair', independent: false, title: 'Executive Chair of the Board', since: '2011-01-01', owned_shares: 3_237_843, confidence: 'high' }),
      item(LEVINSON, 'b2b2b2b2b2b2b2b2', 4e6, { role: 'lead_independent', independent: true, committees: ['People and Compensation Committee'], since: '2000-01-01', owned_shares: 3.7e6, confidence: 'high' })] },
    { type: 'EXECUTIVE_OF', direction: 'in', family: 'leadership', title: 'Executives', count: 2, items: [
      item(COOK, 'e1e1e1e1e1e1e1e1', 3e6, { title: 'Executive Chair of the Board', since: '2026-09-01', total_comp: 74294811, comp_year: 2025, sold_value_12m: 63_845_841, confidence: 'high' }),
      item(TERNUS, 'e2e2e2e2e2e2e2e2', 59567, { title: 'Chief Executive Officer', is_ceo: true, since: '2026-09-01', confidence: 'high' })] },
    { type: 'SUPPLIES', direction: 'in', family: 'supply_chain', title: 'Suppliers (upstream)', count: 1, items: [item(CRUS, RID, 0.91, { revenue_share: 0.91, period: '2026-03-28', confidence: 'high' })] },
    { type: 'HOLDS', direction: 'in', family: 'ownership', title: 'Institutional holders (13F)', count: 1, items: [item(BERKSHIRE, 'f1f1f1f1f1f1f1f1', 0.2204, { value: 65.95e9, confidence: 'high' })] },
    { type: 'FUND_HOLDS', direction: 'in', family: 'ownership', title: 'Held by funds', count: 1, items: [item(VOO, 'f2f2f2f2f2f2f2f2', 0.07, { value: 117e9, confidence: 'high' })] },
  ],
};
const GRAPH = { node: APPLE, center: 'cik:320193', nodes: [APPLE, AAPL, COOK, BERKSHIRE, VOO],
  edges: [edge('ticker:AAPL', 'cik:320193', 'ISSUED_BY', 'structure', 1), edge('cik:1214156', 'cik:320193', 'EXECUTIVE_OF', 'leadership', 3e6, { title: 'Executive Chair' }),
    edge('cik:1067983', 'cik:320193', 'HOLDS', 'ownership', 0.22, { value: 65.95e9 }), edge('series:S000002839', 'cik:320193', 'FUND_HOLDS', 'ownership', 0.07, { value: 117e9 })] };
const CHAIN = { center: 'cik:320193', nodes: [{ ...APPLE, tier: 0 }, { ...CRUS, tier: -1 }, { ...TSMC, tier: -2 }],
  edges: [edge('cik:772406', 'cik:320193', 'SUPPLIES', 'supply_chain', 0.91, { revenue_share: 0.91, confidence: 'high' }),
    edge('cik:1046179', 'cik:772406', 'SUPPLIES', 'supply_chain', null, { role: 'foundry', confidence: 'medium' })] };
const EVIDENCE = { ...edge('cik:772406', 'cik:320193', 'SUPPLIES', 'supply_chain', 0.91, { revenue_share: 0.91, confidence: 'high', as_of: '2026-03-28',
  excerpt: 'Apple, Inc.: revenue 91% (10-K customer concentration, XBRL)', sources: ['doc:0000772406-26-000018'] }), rid: RID, source_node: CRUS, target_node: APPLE,
  documents: [node('doc:0000772406-26-000018', 'document', 'CRUS 10-K 2026-03-28', { form: '10-K', filed: '2026-05-21', url: 'https://www.sec.gov/Archives/edgar/data/772406/crus-10k.htm' })] };

async function mockUniverse(page: Page) {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  await page.route('**/api/v1/universe/stats', route => route.fulfill({ json: { nodes: { Company: 8000, Person: 40 }, edges: { HOLDS: 900 }, aliases: 28600, updated_at: null, engine: 'kuzu', location: 'x' } }));
  await page.route('**/api/v1/universe/search?*', route => route.fulfill({ json: { exact: null, results: [APPLE, AAPL] } }));
  await page.route('**/api/v1/universe/entity/**', route => route.fulfill({ json: ENTITY }));
  await page.route('**/api/v1/universe/supply-chain/**', route => route.fulfill({ json: CHAIN }));
  await page.route(`**/api/v1/universe/relationship/${RID}`, route => route.fulfill({ json: EVIDENCE }));
  await page.route('**/api/v1/universe/graph/cik%3A320193?*', route => route.fulfill({ json: GRAPH }));
  await page.route('**/api/v1/universe/graph/cik%3A1214156?*', route => route.fulfill({ json: { node: COOK, center: 'cik:1214156', nodes: [COOK, APPLE, NIKE],
    edges: [edge('cik:1214156', 'cik:320193', 'EXECUTIVE_OF', 'leadership', 3e6), edge('cik:1214156', 'cik:320187', 'BOARD_MEMBER_OF', 'leadership', 1000)] } }));
}

test('universe: search, entity profile and an interactive graph', async ({ page }) => {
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
  await expect(page.locator('.kpi').filter({ hasText: 'Leadership' })).toContainText('2 board · 2 exec');
  await expect(page.locator('.kpi').filter({ hasText: 'Supply chain' })).toContainText('1 up · 0 down');

  const graph = page.locator('svg.graph-surface');
  await expect(graph).toHaveAccessibleName(/Relationship graph around Apple Inc.: 5 nodes, 4 links/);
  const zoom = page.locator('.graph-zoom');
  const before = await zoom.textContent();
  await page.getByRole('button', { name: 'Zoom in' }).click();
  await expect(zoom).not.toHaveText(before!);
  await page.locator('.graph-frame').focus();
  await page.keyboard.press('0');
  await expect(zoom).toHaveText(before!);
  const legend = page.getByRole('group', { name: 'Show or hide node kinds' });
  await legend.getByRole('button', { name: 'People' }).click();
  await expect(graph).toHaveAccessibleName(/4 nodes, 3 links/);
  await legend.getByRole('button', { name: 'People' }).click();
  await page.locator('.graph-node').filter({ hasText: 'Tim Cook' }).dispatchEvent('dblclick');
  await expect(graph).toHaveAccessibleName(/6 nodes, 5 links/);
  await expect(page.locator('.graph-edge.f-leadership')).toHaveCount(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('universe: leadership, supply chain flows and the source behind a relationship', async ({ page }) => {
  await mockUniverse(page);
  await page.goto('/universe?id=cik%3A320193');
  const sections = page.getByRole('group', { name: 'Relationship sections' });

  await sections.getByRole('button', { name: 'Leadership' }).click();
  const board = page.locator('.leadership-table').first();
  await expect(board.locator('tbody tr').first()).toContainText('Tim Cook');
  await expect(board.locator('tr').filter({ hasText: 'Art Levinson' })).toContainText('Lead independent');
  await expect(board.locator('tr').filter({ hasText: 'Art Levinson' })).toContainText('People and Compensation');
  const executives = page.locator('.leadership-table').nth(1);
  await expect(executives.locator('tbody tr').first()).toContainText('John Ternus');
  await expect(executives.locator('tbody tr').first()).toContainText('CEO');
  await expect(executives.locator('tr').filter({ hasText: 'Tim Cook' })).toContainText('$74.3M (2025)');

  await sections.getByRole('button', { name: 'Supply chain' }).click();
  await expect(page.getByRole('figure', { name: 'Supply chain flows' })).toBeVisible();
  await expect(page.getByText('2 upstream · 0 downstream', { exact: false })).toBeVisible();
  const suppliers = page.locator('.relation-group').filter({ hasText: 'Suppliers (upstream)' });
  await expect(suppliers).toContainText('91% of revenue');
  await suppliers.getByRole('button', { name: 'source' }).click();
  const popover = page.getByRole('dialog', { name: 'Relationship source' });
  await expect(popover).toContainText('revenue 91%');
  await expect(popover).toContainText('high confidence');
  await expect(popover.getByRole('link', { name: 'CRUS 10-K 2026-03-28 ↗' })).toHaveAttribute('href', /crus-10k\.htm$/);
  await page.keyboard.press('Escape');
  await expect(popover).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('universe: a symbol that is not built yet can be built from the page', async ({ page }) => {
  await mockUniverse(page);
  let built = false;
  await page.unroute('**/api/v1/universe/entity/**');
  await page.route('**/api/v1/universe/entity/**', route => built ? route.fulfill({ json: ENTITY }) : route.fulfill({ status: 404, json: { error: 'KO is not in the universe yet; build it first' } }));
  let sent: unknown = null;
  await page.route('**/api/v1/universe/build', route => { built = true; sent = route.request().postDataJSON(); return route.fulfill({ status: 202, json: { id: 'b'.repeat(32), status: 'queued' } }); });
  await page.route(`**/api/v1/universe/jobs/${'b'.repeat(32)}`, route => route.fulfill({ json: { id: 'b'.repeat(32), status: 'succeeded', stage: 'succeeded', error: null,
    result: { universe: ['KO', 'AAPL', 'MSFT'], built: { KO: ['profiles', 'leadership'] }, steps: {} } } }));
  await page.goto('/universe?q=KO');
  await expect(page.getByText('KO is not in the universe yet.')).toBeVisible();
  await page.getByRole('button', { name: 'Build / refresh around KO' }).click();
  await expect(page.locator('.entity-heading').getByRole('heading', { name: 'Apple Inc.' })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: 'Built 1 symbol (KO) · 2 already up to date.' })).toBeVisible();
  expect(sent).toEqual({ symbols: ['KO'], refresh: false });
});

test('universe routes pass through the API proxy', async ({ request }) => {
  const model = await request.get('/api/v1/universe/schema');
  expect(model.ok()).toBeTruthy();
  expect((await model.json()).entities.map((entity: { label: string }) => entity.label)).toContain('Person');
  expect((await request.get('/api/v1/universe/catalog')).ok()).toBeTruthy();
  expect((await request.get('/api/v1/universe/graph/cik:320193?depth=abc')).status()).toBe(400);
  expect((await request.get('/api/v1/universe/supply-chain/cik:320193?depth=abc')).status()).toBe(400);
  expect((await request.post('/api/v1/universe/build', { data: { steps: ['astrology'] } })).status()).toBe(400);
});
