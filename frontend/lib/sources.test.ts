import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pickDefault, sourcesOf, type SourceCatalog } from './sources.ts';

test('source helpers: defaults fall back to usable sources and lists filter by kind', () => {
  const catalog = { defaults: { history: 'polygon_daily', quotes: 'yahoo_quotes', options: 'cboe_options', stream: 'yahoo_stream' }, sources: [
    { id: 'yahoo_daily', label: 'Yahoo', provider: 'yahoo_finance', kind: 'history', configured: true },
    { id: 'polygon_daily', label: 'Polygon', provider: 'polygon', kind: 'history', configured: false },
    { id: 'tiingo_daily', label: 'Tiingo', provider: 'tiingo', kind: 'history', configured: true },
    { id: 'yahoo_quotes', label: 'Yahoo quotes', provider: 'yahoo_finance', kind: 'quotes', configured: true },
  ] } as SourceCatalog;
  assert.equal(pickDefault(catalog, 'history'), 'yahoo_daily', 'an unusable default falls back to the first usable source');
  assert.equal(pickDefault({ ...catalog, defaults: { ...catalog.defaults, history: 'tiingo_daily' } }, 'history'), 'tiingo_daily');
  assert.equal(pickDefault(catalog, 'history', source => source.provider === 'tiingo'), 'tiingo_daily');
  assert.deepEqual(sourcesOf(catalog, ['quotes']).map(source => source.id), ['yahoo_quotes']);
});
