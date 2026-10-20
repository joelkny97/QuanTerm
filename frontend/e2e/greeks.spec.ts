import { test, expect } from '@playwright/test';

test('a paper book shows dollar greeks by underlying and position', async ({ page, request }) => {
  const name = `Greeks book ${Date.now()}`;
  const created = await request.post('/api/v1/portfolio-books', { data: { name, cash: 50000 } });
  expect(created.ok()).toBeTruthy();
  const book = await created.json();
  const greeks = (delta: number, extra: object = {}) => ({ underlying: 'ACME', delta_units: delta / 100, iv: null, dollar_delta: delta, gamma_1pct: 0, vega: 0, theta: 0, status: 'ok', ...extra });
  const position = (id: string, symbol: string, kind: string, quantity: string, g: object, extra: object = {}) => ({ book_id: book.id, book: name, id, symbol, kind, quantity, multiplier: kind === 'option' ? '100' : '1',
    average_cost: '1', mark: '1', mark_time: null, mark_source: 'book', market_value: '0', unrealized_pnl: '0', day_change_percent: null, greeks: g, ...extra });
  await page.route('**/api/v1/portfolio/summary', route => route.fulfill({ json: {
    as_of: '2026-10-20T20:00:00Z', totals: {}, books: [], exposure: [], assumptions: [],
    positions: [
      position('s1', 'ACME', 'stock', '100', greeks(10000)),
      position('o1', 'ACME-C105', 'option', '-1', greeks(-3200, { iv: 0.3, gamma_1pct: -260, vega: -28, theta: 4.1 }), { underlying: 'ACME', expiry: '2026-12-18', strike: '105', right: 'call' }),
      position('x1', 'OTHER', 'stock', '5', greeks(500, { underlying: 'OTHER' }), {}),
    ].map(item => item.id === 'x1' ? { ...item, book_id: 'someone-else' } : item),
  } }));
  await page.goto('/portfolio');
  await page.getByRole('button', { name, exact: true }).click();
  await page.getByRole('button', { name: 'Greeks', exact: true }).click();
  await expect(page.locator('.kpi').filter({ hasText: 'Dollar delta' })).toContainText('$6,800.00');
  await expect(page.locator('.kpi').filter({ hasText: 'Theta' })).toContainText('$4.10');
  await expect(page.getByRole('cell', { name: 'OTHER' })).toHaveCount(0);
  await expect(page.getByRole('cell', { name: '30.0%' })).toBeVisible();
});
