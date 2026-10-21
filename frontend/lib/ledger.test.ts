import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ledgerPath, signed, sortProposals, type Proposal } from './ledger.ts';

test('ledger helpers: paths, signed amounts and the order suggestions are shown in', () => {
  assert.equal(ledgerPath('a'.repeat(32), '/documents'), `/api/ledger/v1/ledger/sheets/${'a'.repeat(32)}/documents`);
  assert.equal(signed('-84.12'), '−$84.12');
  assert.equal(signed('4200'), '+$4,200.00');
  const proposal = (id: string, kind: 'item' | 'sheet', confidence: Proposal['confidence'], needs: string[] = []) => ({ id, kind, confidence, needs, title: id }) as Proposal;
  assert.deepEqual(sortProposals([proposal('flows', 'sheet', 'high'), proposal('loan', 'item', 'medium', ['value']), proposal('card', 'item', 'low'), proposal('chase', 'item', 'high')]).map(p => p.id),
    ['chase', 'card', 'flows', 'loan'], 'ready items first (by confidence), then sheet figures and items that need input');
});
