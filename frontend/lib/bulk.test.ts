import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addSymbols, jobSummary, parseSymbols, type BulkJob } from './bulk.ts';

test('bulk helpers: pasted symbol lists, merged selections and progress lines', () => {
  assert.deepEqual(parseSymbols('aapl, MSFT;$nvda\tbrk.b\n^gspc eurusd=x  AAPL bad!symbol'), { symbols: ['AAPL', 'MSFT', 'NVDA', 'BRK.B', '^GSPC', 'EURUSD=X'], invalid: ['bad!symbol'] });
  assert.deepEqual(parseSymbols('  '), { symbols: [], invalid: [] });
  assert.deepEqual(addSymbols(['AAPL', 'MSFT'], ['MSFT', 'NVDA', 'NVDA']), ['AAPL', 'MSFT', 'NVDA']);
  const job = { status: 'running', done: 3, total: 10, rows: 1500, results: {} } as unknown as BulkJob;
  assert.equal(jobSummary(job), '3 of 10 symbols · 1,500 rows');
  assert.equal(jobSummary({ ...job, status: 'partial', done: 10, results: { X: { ok: false, rows: 0 } } }), '9 of 10 symbols · 1,500 rows · 1 failed');
});
