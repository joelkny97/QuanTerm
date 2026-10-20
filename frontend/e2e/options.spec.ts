import { test, expect } from '@playwright/test';
import { mockMarkets } from './fixtures';

const chain = (expiration: string) => ({ id: 'a'.repeat(32), symbol: 'AAPL', provider: 'Cboe', source: 'cboe_options', fetched_at: '2026-10-20T15:00:00Z',
  expiration, expirations: ['2099-10-23', '2099-10-30'], underlying: 339.7, iv30: 26.8, note: 'Cboe delayed quotes',
  rows: [{ contract: 'AAPL991023C00340000', option_type: 'call', strike: 340, bid: 5.1, ask: 5.3, iv: 0.27, delta: 0.51 }] });

test('options default to Cboe with greeks and switch expirations', async ({ page }) => {
  await mockMarkets(page);
  await page.route('**/api/v1/data/quotes', route => route.fulfill({ json: { quotes: [] } }));
  const bodies: Record<string, unknown>[] = [];
  await page.route('**/api/v1/data/options', route => { const body = route.request().postDataJSON(); bodies.push(body); return route.fulfill({ json: chain(String(body.expiration ?? '2099-10-23')) }); });
  await page.goto('/data/options?symbol=AAPL');
  await expect(page.getByLabel('Options source')).toHaveValue('cboe_options');
  await page.getByRole('button', { name: 'Fetch options' }).click();
  await expect(page.getByRole('heading', { name: 'AAPL · 2099-10-23 · 1 contracts' })).toBeVisible();
  await expect(page.getByText('Cboe · underlying 339.7 · 30-day IV 26.8%')).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'delta' })).toBeVisible();
  await page.getByRole('button', { name: '2099-10-30' }).click();
  await expect(page.getByRole('heading', { name: 'AAPL · 2099-10-30 · 1 contracts' })).toBeVisible();
  expect(bodies.map(body => body.expiration)).toEqual([undefined, '2099-10-30']);
  expect(bodies[0].source).toBe('cboe_options');
});
