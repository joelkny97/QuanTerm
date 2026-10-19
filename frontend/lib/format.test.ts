import assert from 'node:assert/strict';
import { test } from 'node:test';
import { errorMessage, money, percent, price, signedPercent, tone } from './format.ts';
import { isActive, NAV, suggest } from './nav.ts';
import { CLOCKS, isOpen } from './market-hours.ts';

test('formatters handle API decimal strings and missing values', () => {
  assert.equal(money('9500'), '$9,500.00');
  assert.equal(percent(0.0125), '1.25%');
  assert.equal(percent(null), '—');
  assert.equal(signedPercent(1.2), '+1.20%');
  assert.equal(signedPercent(-0.5), '-0.50%');
  assert.equal(price(undefined), '—');
  assert.equal(price(1234.5), '1,234.50');
  assert.equal(tone(-1), 'negative');
  assert.equal(tone(0), '');
});

test('error messages never leak an "Error:" prefix', () => {
  assert.equal(errorMessage(new Error('Bad request')), 'Bad request');
  assert.equal(errorMessage({}, 'Fallback'), 'Fallback');
});

test('rail highlights the section for nested routes only', () => {
  const item = (href: string) => NAV.find(entry => entry.href === href)!;
  const markets = item('/'), data = item('/data/historical');
  assert.equal(isActive(markets, '/'), true);
  assert.equal(isActive(markets, '/backtest'), false);
  assert.equal(isActive(data, '/data/options'), true);
  assert.equal(isActive(data, '/database'), false);
});

test('command bar resolves pages and symbol commands', () => {
  assert.equal(suggest('bt')[0].href, '/backtest');
  assert.equal(suggest('BT aapl')[0].href, '/backtest?symbol=AAPL');
  assert.equal(suggest('AAPL <GO>')[0].href, '/?symbol=AAPL');
  assert.equal(suggest('^gspc')[0].href, '/?symbol=%5EGSPC');
  assert.equal(suggest('eurusd=x')[1].href, '/data/historical?symbol=EURUSD%3DX');
  assert.equal(suggest('opt msft')[0].href, '/data/options?symbol=MSFT');
  assert.equal(suggest('rs spy qqq')[0].href, '/research?symbols=SPY,QQQ');
  assert.ok(suggest('library').some(item => item.href === '/library'));
  assert.deepEqual(suggest('BT not a symbol!'), []);
});

test('exchange sessions respect local time and weekends', () => {
  const ny = CLOCKS[0];
  assert.equal(isOpen(ny, new Date('2026-10-12T14:00:00Z')), true);  // Mon 10:00 NY
  assert.equal(isOpen(ny, new Date('2026-10-12T21:00:00Z')), false); // Mon 17:00 NY
  assert.equal(isOpen(ny, new Date('2026-10-10T15:00:00Z')), false); // Saturday
});

test('symbol pattern accepts global instruments', async () => {
  const { isSymbol } = await import('./nav.ts');
  for (const value of ['AAPL', '^GSPC', 'EURUSD=X', 'ES=F', 'BTC-USD', '000001.SS', 'DX-Y.NYB']) assert.ok(isSymbol(value), value);
  for (const value of ['', 'A B', 'AAPL;', '^', 'ES=Z']) assert.ok(!isSymbol(value), value);
});
