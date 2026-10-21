import assert from 'node:assert/strict';
import { test } from 'node:test';
import { compactMoney, relationDetail, relationTitle, sectionOf, supplyFlows, symbolOf } from './universe.ts';

test('universe relationships read naturally from either end', () => {
  assert.equal(relationTitle('HOLDS', 'in'), 'Institutional holders (13F)');
  assert.equal(relationTitle('SUPPLIES', 'in'), 'Suppliers (upstream)');
  assert.equal(relationTitle('SUPPLIES', 'out', 'Customers (downstream)'), 'Customers (downstream)');
  assert.equal(sectionOf('BOARD_MEMBER_OF'), 'leadership');
  assert.equal(sectionOf('COMPETES_WITH', 'peers'), 'supply');
  assert.equal(sectionOf('DISCLOSES'), 'references');
  assert.equal(compactMoney(65_950_296_923), '$66.0B');
  assert.equal(compactMoney(null), '—');
  assert.equal(relationDetail('HOLDS', 0.2204, { value: 65.95e9, call_value: 5e6 }), '$66.0B · 22.04% of portfolio · calls $5.0M');
  assert.equal(relationDetail('BOARD_MEMBER_OF', 3e6, { role: 'lead_independent', independent: true, committees: ['Audit Committee', 'People and Compensation Committee'], since: '2000-01-01' }),
    'Lead independent director · independent · Audit, People and Compensation · since 2000');
  assert.equal(relationDetail('EXECUTIVE_OF', 3e6, { title: 'Chief Executive Officer', since: '2026-09-01', total_comp: 74294811, comp_year: 2025 }),
    'Chief Executive Officer · since 2026-09-01 · pay $74.3M (2025)');
  assert.equal(relationDetail('SUPPLIES', 0.91, { revenue_share: 0.91, period: '2026-03-28' }), '91% of revenue · 2026-03-28');
  assert.equal(relationDetail('SUPPLIES', null, { role: 'foundry', single_source: true }), 'foundry · single source');
  assert.equal(symbolOf({ id: 'ticker:BRK-B', props: {} }), 'BRK-B');
  assert.equal(symbolOf({ id: 'cik:320193', props: { tickers: ['AAPL'] } }), 'AAPL');
  assert.equal(symbolOf({ id: 'cik:1214156', props: {} }), null);
});

test('supply chain flows run from the furthest supplier tier to customers', () => {
  const node = (id: string, label: string, tier: number) => ({ id, label, tier, type: 'company', props: {}, updated_at: null });
  const edge = (src: string, dst: string, props: Record<string, unknown>) => ({ rid: `${src}>${dst}`, src, dst, type: 'SUPPLIES', family: 'supply_chain', weight: null, props, step: 'annual', updated_at: '' });
  const flows = supplyFlows({ center: 'cik:772406', nodes: [node('cik:772406', 'Cirrus', 0), node('org:gf', 'GlobalFoundries', -1), node('cik:320193', 'Apple', 1), node('org:fox', 'Foxconn', 1)],
    edges: [edge('org:gf', 'cik:772406', { role: 'foundry', confidence: 'medium' }), edge('cik:772406', 'cik:320193', { revenue_share: 0.91, confidence: 'high' }),
      edge('cik:772406', 'org:fox', { receivables_share: 0.39 })] });
  assert.deepEqual(flows.nodes.map(n => [n.id, n.column]), [['cik:772406', 1], ['org:gf', 0], ['cik:320193', 2], ['org:fox', 2]]);
  assert.deepEqual(flows.links.map(l => [l.from, l.to, l.weight, l.share]), [['org:gf', 'cik:772406', 0.04, 'foundry'], ['cik:772406', 'cik:320193', 0.91, '91% of our revenue'],
    ['cik:772406', 'org:fox', 0.39, '39% of receivables']]);
});
