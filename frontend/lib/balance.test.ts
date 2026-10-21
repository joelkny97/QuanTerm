import assert from 'node:assert/strict';
import { test } from 'node:test';
import { currency, grouped, ratioViews, type BalanceSheet } from './balance.ts';

test('balance sheet amounts and ratios read clearly', () => {
  assert.equal(currency('309000'), '$309,000');
  assert.equal(currency(-1234.6), '−$1,235');
  assert.equal(currency(null), '—');
  assert.equal(currency('1000', 'EUR'), '€1,000');
  const views = Object.fromEntries(ratioViews({ debt_to_assets: 0.495, net_worth_to_assets: 0.5, liquidity_ratio: 20.67, emergency_fund_months: 2.5,
    debt_to_income: 0.25, savings_rate: 0.4, invested_share: 0.16, weighted_apr: 6.18 }).map(view => [view.key, view]));
  assert.deepEqual([views.emergency_fund_months.value, views.emergency_fund_months.tone], ['2.5 months', 'negative']);
  assert.deepEqual([views.debt_to_income.value, views.debt_to_income.tone], ['25%', 'positive']);
  assert.deepEqual([views.liquidity_ratio.value, views.weighted_apr.value, views.debt_to_assets.tone], ['20.67×', '6.18%', '']);
  assert.equal(ratioViews({ debt_to_assets: null, net_worth_to_assets: null, liquidity_ratio: null, emergency_fund_months: null, debt_to_income: null,
    savings_rate: null, invested_share: null, weighted_apr: null }).every(view => view.value === '—' && view.tone === ''), true);
});

test('items group by category with subtotals, largest first', () => {
  const item = (id: string, category: string, value: string) => ({ id, kind: 'asset', category, name: id, current_value: value }) as BalanceSheet['items'][number];
  const sheet = { items: [item('a', 'cash', '100'), item('b', 'cash', '900'), item('c', 'real_estate', '5000')], by_category: { asset: { cash: '1000', real_estate: '5000' }, liability: {} } } as unknown as BalanceSheet;
  assert.deepEqual(grouped(sheet, 'asset', { cash: 'Cash' }).map(group => [group.label, group.total, group.items.map(i => i.id)]), [['Cash', '1000', ['b', 'a']], ['real_estate', '5000', ['c']]]);
});
