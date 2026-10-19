import { test, expect } from '@playwright/test';

for (const [name,response] of [
  ['legacy',{strategies:['buy_and_hold']}],
  ['malformed',{saved:[null],catalog:null}],
] as const) {
  test(`strategy screens tolerate ${name} API responses`,async({page})=>{
    const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/v1/strategies',route=>route.fulfill({json:response}));
    await page.route('**/api/v1/data/quotes',route=>route.fulfill({json:{quotes:[]}}));
    await page.goto('/backtest');
    await page.getByRole('button',{name:'Saved',exact:true}).click();
    await expect(page.getByRole('combobox',{name:'Saved strategy',exact:true})).toBeVisible();
    await expect(page.getByRole('alert').filter({hasText:'strategies'})).toBeVisible();
    await expect(page.getByRole('button',{name:'Run backtest',exact:true})).toBeEnabled();
    await page.goto('/strategies');
    await expect(page.getByRole('heading',{name:'Strategy builder',exact:true})).toBeVisible();
    await expect(page.getByRole('status')).toContainText('catalog is unavailable');
    expect(errors).toEqual([]);
  });
}

test('a backtest can be armed live and its signals appear on the Signals page', async ({ page }) => {
  const latest = { id: 'c'.repeat(32), armed_id: 'd'.repeat(32), name: 'DEMO · Moving-average trend', symbol: 'DEMO', session: '2026-01-12', decision_time: null,
    target_weight: 1, previous_weight: null, action: 'enter long', changed: true, reason: 'fast_above_slow', close: 96, created_at: '2026-01-12T22:00:00Z' };
  const armed = { id: 'd'.repeat(32), name: latest.name, symbol: 'DEMO', status: 'active', created_at: '2026-01-12T22:00:00Z', last_run_at: null, last_session: '2026-01-12', last_error: null, config: {}, latest };
  let posted: Record<string, unknown> = {};
  await page.route('**/api/v1/signals/armed', route => {
    if (route.request().method() === 'POST') { posted = route.request().postDataJSON(); return route.fulfill({ status: 201, json: armed }); }
    return route.fulfill({ json: { armed: [armed] } });
  });
  await page.route('**/api/v1/signals?*', route => route.fulfill({ json: { signals: [latest] } }));
  await page.goto('/backtest');
  await page.getByRole('button', { name: 'Run backtest' }).click();
  await expect(page.getByRole('status').first()).toHaveText('Run complete');
  await page.getByRole('button', { name: 'Arm live' }).click();
  await expect(page.getByText(/armed · latest: enter long/)).toBeVisible();
  expect(posted).toMatchObject({ symbol: 'DEMO', adjustment: 'total_return', allow_short: false });
  expect(posted.strategy_definition).toBeTruthy();
  await page.getByRole('link', { name: 'View live signals →' }).click();
  await expect(page).toHaveURL('/signals');
  await expect(page.getByRole('cell', { name: 'Long 100%' }).first()).toBeVisible();
  await expect(page.getByRole('cell', { name: 'enter long' }).first()).toBeVisible();
});

test('signal routes pass through the API proxy', async ({ request }) => {
  const armed = await request.get('/api/v1/signals/armed');
  expect(armed.ok()).toBeTruthy();
  expect((await request.get('/api/v1/signals?limit=5')).ok()).toBeTruthy();
  const rejected = await request.post('/api/v1/signals/armed', { data: { symbol: 'DEMO' } });
  expect(rejected.status()).toBe(400);
});

test('the config rail backtests an SDK module and shows per-decision signal analysis', async ({ page }) => {
  await page.goto('/backtest');
  await page.getByRole('button', { name: 'SDK module', exact: true }).click();
  await page.getByLabel('SDK module').selectOption('trend_vol_filter:TrendVolFilter');
  await page.getByLabel('Parameter fast').fill('2');
  await page.getByLabel('Parameter slow').fill('3');
  await page.getByLabel('Parameter vol_window').fill('2');
  await page.getByLabel('Parameter max_vol').fill('5');
  const submitted = page.waitForRequest(request => request.url().endsWith('/api/v1/backtests/jobs'));
  await page.getByRole('button', { name: 'Run backtest' }).click();
  expect((await submitted).postDataJSON().config.strategy_definition).toEqual({ kind: 'custom', key: 'trend_vol_filter:TrendVolFilter', params: { fast: 2, slow: 3, vol_window: 2, max_vol: 5 } });
  await expect(page.getByRole('status').first()).toHaveText('Run complete');
  await page.getByRole('button', { name: 'Signals', exact: true }).click();
  await expect(page.getByText(/Edge by decision|No position changes/)).toBeVisible();
});
