import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseRef, shortRef, stepStates } from './llm.ts';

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
