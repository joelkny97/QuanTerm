import assert from 'node:assert/strict';
import { test } from 'node:test';
import { describeFact, parseRef, parseSse, shortRef, splitCitations, stepStates } from './llm.ts';

test('analysis helpers: references from links and text, chip labels and step progress', () => {
  const id = 'cdf59ef442564503885e102b6ff249f3';
  assert.deepEqual(parseRef(`run:${id}`), { kind: 'run', id });
  assert.deepEqual(parseRef(`look at ${id.toUpperCase()} please`), { kind: null, id });
  assert.equal(parseRef('run:short'), null);
  assert.equal(shortRef({ kind: 'session', id }), 'session:cdf59ef4');
  const plan = [{ title: 'A', facts: [] }, { title: 'B', facts: [] }, { title: 'C', facts: [] }];
  assert.deepEqual(stepStates({ plan, notes: [{ step: 'A', text: '' }], status: 'running' }), ['done', 'running', 'waiting']);
  assert.deepEqual(stepStates({ plan, notes: [], status: 'failed' }), ['waiting', 'waiting', 'waiting']);
  assert.deepEqual(stepStates({ plan, notes: [], status: 'succeeded' }), ['done', 'done', 'done'], 'steps without notes finish with the answer');
});

test('stream and citation helpers: SSE across chunks with heartbeats, [F#] citations, fact descriptions', () => {
  const first = parseSse('event: turn\ndata: {"turn_id":"t1"}\n\n: keep-alive\n\nevent: step\ndata: {"node":"rou');
  assert.deepEqual(first.events, [{ event: 'turn', data: { turn_id: 't1' } }]);
  const second = parseSse(first.rest + 'te"}\n\nevent: final\r\ndata: {"answer":"ok"}\r\n\r\n');
  assert.deepEqual(second.events, [{ event: 'step', data: { node: 'route' } }, { event: 'final', data: { answer: 'ok' } }]);
  assert.equal(second.rest, '');
  assert.deepEqual(splitCitations('P/E 34.2 [F3] vs 31.0 [F9, F10].'), [
    { text: 'P/E 34.2 ' }, { cite: ['F3'], raw: '[F3]' }, { text: ' vs 31.0 ' }, { cite: ['F9', 'F10'], raw: '[F9, F10]' }, { text: '.' }]);
  assert.deepEqual(splitCitations('no citations [1]'), [{ text: 'no citations [1]' }]);
  assert.equal(describeFact({ id: 'F3', key: 'valuation.AAPL.pe_ttm', label: 'AAPL pe ttm', value: 34.2, unit: '', period: '2026-10-24', specialist: 'valuation',
    source: { tool: 'get_valuation', args: {} } }), 'AAPL pe ttm: 34.2 (2026-10-24) · from get_valuation');
});
