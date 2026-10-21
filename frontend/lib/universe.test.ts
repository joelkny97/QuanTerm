import assert from 'node:assert/strict';
import { test } from 'node:test';
import { compactMoney, relationDetail, relationSection, relationTitle, symbolOf } from './universe.ts';

test('universe relationships read naturally from either end', () => {
  assert.equal(relationTitle('HOLDS', 'in'), 'Institutional holders (13F)');
  assert.equal(relationTitle('HOLDS', 'out'), '13F holdings');
  assert.equal(relationTitle('DIRECTOR_OF', 'out'), 'Director at');
  assert.equal(relationSection('OWNS_10PCT'), 'people');
  assert.equal(compactMoney(65_950_296_923), '$66.0B');
  assert.equal(compactMoney(1.67e12), '$1.7T');
  assert.equal(relationDetail('HOLDS', 0.2204, { value: 65.95e9, call_value: 5e6 }), '$66.0B · 22.04% of portfolio · calls $5.0M');
  assert.equal(relationDetail('OFFICER_OF', 3e6, { title: 'Executive Chair', owned_shares: 3_237_843, sold_value_12m: 63_845_841 }), 'Executive Chair · 3.2M shares · sold $63.8M');
  assert.equal(symbolOf({ id: 'ticker:BRK-B', props: {} }), 'BRK-B');
  assert.equal(symbolOf({ id: 'cik:320193', props: { tickers: ['AAPL'] } }), 'AAPL');
  assert.equal(symbolOf({ id: 'cik:1214156', props: {} }), null);
});
