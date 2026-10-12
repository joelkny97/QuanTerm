import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addRefs, backoff, removeRefs, streamUrl } from './market-socket.ts';
import { movers, priceDigits, withLive } from './markets.ts';

test('reference counts send one subscribe and one unsubscribe per symbol', () => {
  const refs = new Map<string, number>();
  assert.deepEqual(addRefs(refs, ['^GSPC', 'AAPL']), ['^GSPC', 'AAPL']);
  assert.deepEqual(addRefs(refs, ['AAPL']), []);
  assert.deepEqual(removeRefs(refs, ['AAPL']), []);
  assert.deepEqual(removeRefs(refs, ['AAPL', '^GSPC']), ['AAPL', '^GSPC']);
  assert.deepEqual(removeRefs(refs, ['AAPL']), []);
  assert.equal(refs.size, 0);
});

test('reconnect backoff doubles to a 30 second ceiling', () => {
  assert.deepEqual([0, 1, 2, 5, 10].map(backoff), [1000, 2000, 4000, 30000, 30000]);
});

test('stream URL follows the page host unless configured', () => {
  assert.equal(streamUrl(undefined, { protocol: 'http:', hostname: '127.0.0.1' }), 'ws://127.0.0.1:5002');
  assert.equal(streamUrl(undefined, { protocol: 'https:', hostname: 'desk.local' }), 'wss://desk.local:5002');
  assert.equal(streamUrl('ws://stream:9000', { protocol: 'http:', hostname: 'x' }), 'ws://stream:9000');
});

test('live ticks recompute change against the previous close', () => {
  const row = { price: 100, previous_close: 98, change: 2, change_percent: 2.04 };
  assert.deepEqual(withLive(row), { price: 100, change: 2, change_percent: 2.04, live: false });
  const live = withLive(row, { s: 'X', p: 99, src: 'stream' });
  assert.equal(live.price, 99);
  assert.equal(live.change, 1);
  assert.ok(Math.abs(live.change_percent! - 1.0204) < 1e-3);
  assert.equal(withLive({ price: null, previous_close: null }, { s: 'X', p: 5, cp: -1, src: 'poll' }).change_percent, -1);
});

test('quote precision and movers', () => {
  assert.equal(priceDigits({ asset_class: 'fx', symbol: 'EURUSD=X' }), 4);
  assert.equal(priceDigits({ asset_class: 'fx', symbol: 'USDJPY=X' }), 3);
  assert.equal(priceDigits({ asset_class: 'index', symbol: '^GSPC' }), 2);
  const rows = [1.5, -2, 0.3, -0.1, null, 4].map((change_percent, i) => ({ id: i, change_percent }));
  const result = movers(rows, 2);
  assert.deepEqual(result.up.map(r => r.id), [5, 0]);
  assert.deepEqual(result.down.map(r => r.id), [1, 3]);
});

test('live ticks revalue market positions but not options', async () => {
  const { livePosition } = await import('./portfolio.ts');
  const stock = { kind: 'stock' as const, quantity: '10', multiplier: '1', average_cost: '100', mark: '105', market_value: '1050', unrealized_pnl: '50' };
  assert.deepEqual(livePosition(stock), { mark: 105, market_value: 1050, unrealized_pnl: 50, live: false });
  assert.deepEqual(livePosition(stock, { s: 'AAPL', p: 110, src: 'stream' }), { mark: 110, market_value: 1100, unrealized_pnl: 100, live: true });
  assert.equal(livePosition({ ...stock, kind: 'option' }, { s: 'X', p: 1, src: 'stream' }).live, false);
});
