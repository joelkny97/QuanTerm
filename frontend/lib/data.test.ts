import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parseMarketData, SAMPLE_CSV } from './data.ts';

test('CSV, JSON rows, and exported inputs round trip', () => {
  const rows = parseMarketData('\uFEFF' + SAMPLE_CSV.replaceAll('\n', '\r\n'));
  assert.equal(rows.length, 6);
  assert.equal(rows[0].open, 100);
  assert.deepEqual(parseMarketData(JSON.stringify({ inputs: rows })), rows);
  assert.deepEqual(parseMarketData(JSON.stringify({ rows })), rows);
  assert.deepEqual(parseMarketData(JSON.stringify(rows)), rows);
});
test('quoted CSV fields preserve embedded commas and quotes', () => {
  const rows = parseMarketData(SAMPLE_CSV.replace('DEMO,2026-01-05', '"DE,MO" ,2026-01-05'));
  assert.equal(rows[0].symbol, 'DE,MO');
});
test('rejects malformed input and excessive data', () => {
  for (const input of ['', '[]', '{}', '{oops', SAMPLE_CSV.replace('100,102', ',102'), SAMPLE_CSV.replace('100,102', 'NaN,102'), SAMPLE_CSV.replace('symbol,timestamp', 'open,timestamp'), SAMPLE_CSV + ',extra', '"unclosed', JSON.stringify(Array(2001).fill({}))]) {
    assert.throws(() => parseMarketData(input));
  }
});
