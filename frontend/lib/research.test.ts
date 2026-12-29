import assert from 'node:assert/strict';
import { test } from 'node:test';
import { frontierLink, isBlockId, nextId, parseWeights, referencesBefore, removeBlock, renameBlock, TEMPLATES, type Catalog, type Pipeline } from './research.ts';

const catalog = {
  fields: ['open', 'high', 'low', 'close', 'volume'], tests: [], max_blocks: 40,
  blocks: [{ op: 'sma', output: 'series' }, { op: 'gt', output: 'bool' }, { op: 'zscore', output: 'series' }, { op: 'lt', output: 'bool' }],
} as unknown as Catalog;

const pipeline: Pipeline = TEMPLATES[0].pipeline();

test('references only point backwards and respect output type', () => {
  assert.deepEqual(referencesBefore(pipeline, 1, catalog), ['open', 'high', 'low', 'close', 'volume', 'fast']);
  assert.deepEqual(referencesBefore(pipeline, 3, catalog, 'bool'), ['trend']);
});

test('renaming a block rewrites every reference', () => {
  const renamed = renameBlock(pipeline, 'slow', 'long_ma');
  assert.equal(renamed.blocks[1].id, 'long_ma');
  assert.equal(renamed.blocks[2].params.other, 'long_ma');
  assert.equal(renamed.signal?.entry, 'trend');
});

test('removing a referenced block clears dangling signal and score', () => {
  const removed = removeBlock(pipeline, 'trend');
  assert.equal(removed.signal, undefined);
  assert.equal(removeBlock(pipeline, 'fast').score, undefined);
  const event = TEMPLATES[1].pipeline();
  assert.equal(removeBlock(event, 'reverted').signal?.mode, 'state', 'event signals fall back to state without an exit');
});

test('generated ids are unique and valid', () => {
  assert.equal(nextId(pipeline, 'sma'), 'sma');
  assert.equal(nextId({ blocks: [{ id: 'sma', op: 'sma', params: {} }] }, 'sma'), 'sma_2');
  assert.ok(isBlockId('spread_z') && !isBlockId('Close') && !isBlockId('1x'));
  assert.equal(TEMPLATES[4].pipeline('QQQ').blocks[0].params.symbol, 'QQQ');
});

test('frontier links carry the universe, dates and current weights, and parse back', () => {
  const link = frontierLink(['AAPL', 'MSFT', 'XOM'], '2023-01-01', '2025-12-31', { AAPL: 0.5, MSFT: 0.5000004, XOM: 0, GOOG: 0.2 });
  const params = new URL(link, 'http://x').searchParams;
  assert.equal(params.get('mode'), 'portfolio');
  assert.equal(params.get('symbols'), 'AAPL,MSFT,XOM');
  assert.equal(params.get('start'), '2023-01-01');
  assert.deepEqual(parseWeights(params.get('weights')), { AAPL: 0.5, MSFT: 0.5 });
  assert.equal(new URL(frontierLink(['A', 'B']), 'http://x').searchParams.get('weights'), null);
  assert.equal(parseWeights('junk,,X:abc'), undefined);
});
