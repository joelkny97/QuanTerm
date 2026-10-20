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
  await page.route('**/api/v1/options/AAPL/metrics', route => route.fulfill({ json: { note: 'History accumulates from daily captures', latest: { atm_iv_30: 0.274, atm_iv_90: 0.25, term_slope: -0.024, skew_25d: 0.048, put_call_volume: 0.89, put_call_oi: 0.83, iv_rv_spread: 0.05, realized_vol_20: 0.22, gamma_exposure: 5.4e8 },
    history: [{ session: '2026-10-19', atm_iv_30: 0.27, skew_25d: 0.05, put_call_volume: 0.9, iv_rv_spread: 0.04, gamma_exposure: 5e8 }] } }));
  await page.goto('/data/options?symbol=AAPL');
  await expect(page.getByLabel('Options source')).toHaveValue('cboe_options');
  await page.getByRole('button', { name: 'Fetch options' }).click();
  await expect(page.getByRole('heading', { name: 'AAPL · 2099-10-23 · 1 contracts' })).toBeVisible();
  await expect(page.getByText('Cboe · underlying 339.7 · 30-day IV 26.8%')).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'delta' })).toBeVisible();
  await expect(page.locator('.kpi').filter({ hasText: 'ATM IV · 30 days' })).toContainText('27.4%');
  await expect(page.locator('.kpi').filter({ hasText: 'IV − realized' })).toContainText('GEX $540.0M/1%');
  await page.getByRole('button', { name: '2099-10-30' }).click();
  await expect(page.getByRole('heading', { name: 'AAPL · 2099-10-30 · 1 contracts' })).toBeVisible();
  expect(bodies.map(body => body.expiration)).toEqual([undefined, '2099-10-30']);
  expect(bodies[0].source).toBe('cboe_options');
});

test('options metrics route passes through the proxy', async ({ request }) => {
  const response = await request.get('/api/v1/options/AAPL/metrics?limit=abc');
  expect(response.status()).toBe(400);
  expect((await response.json()).error).toContain('limit');
});
