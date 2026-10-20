import assert from 'node:assert/strict';
import test from 'node:test';
import { changesLabel, positionLabel, targetLabel, type LiveSignal } from './signals.ts';

const base = { id: 'x', armed_id: 'a', name: 'n', symbol: 'AAA+2', session: '2025-06-30', decision_time: null, target_weight: null, previous_weight: null,
  action: 'rebalance', changed: true, reason: '', close: null, created_at: '' } satisfies LiveSignal;

test('single-name and portfolio targets read as positions', () => {
  assert.equal(positionLabel(-0.5), 'Short 50%');
  assert.equal(positionLabel(0), 'Flat');
  const portfolio: LiveSignal = { ...base, kind: 'portfolio', targets: { AAA: 0.2, BBB: 0.5, CCC: 0.1, DDD: 0.1, EEE: 0.1 },
    changes: [{ symbol: 'BBB', action: 'buy', from: 0, to: 0.5 }, { symbol: 'ZZZ', action: 'sell', from: 0.3, to: 0 }] };
  assert.equal(targetLabel(portfolio), 'BBB 50% · AAA 20% · CCC 10% · DDD 10% +1');
  assert.equal(changesLabel(portfolio), 'buy BBB · sell ZZZ');
  assert.equal(targetLabel({ ...portfolio, targets: {} }), 'All cash');
  assert.equal(targetLabel(null), 'No signal yet');
});
