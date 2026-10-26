import assert from 'node:assert/strict';
import { test } from 'node:test';
import { answerBlocks, describeFact, factLink, isComputed, linkFigures, parseRef, parseSse, shortRef, splitCitations, stepStates, type Fact } from './llm.ts';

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

test('figures carry their citations as links to the data behind them', () => {
  assert.deepEqual(linkFigures('NVDA closed at $526.01 [F1] on 2026-10-23 and fell 7.9% over the week [F3]. Volume 2.00 million [F8].'), [
    { text: 'NVDA closed at ' }, { figure: '$526.01', ids: ['F1'] }, { text: ' on 2026-10-23 and fell ' }, { figure: '7.9%', ids: ['F3'] },
    { text: ' over the week. Volume ' }, { figure: '2.00 million', ids: ['F8'] }, { text: '.' }]);
  assert.deepEqual(linkFigures('[F41] shows the net margin at 21.0%.'), [{ source: ['F41'] }, { text: ' shows the net margin at 21.0%.' }], 'a citation before its figure stays a source link');
  assert.deepEqual(linkFigures('Revenue rose. [F2] Margins too.'), [{ text: 'Revenue rose.' }, { source: ['F2'] }, { text: ' Margins too.' }]);
  const fact = (key: string, tool: string, args: Record<string, unknown> = {}): Fact => ({ id: 'F1', key, label: 'x', value: 1, unit: '', period: null, specialist: 'price', source: { tool, args } });
  assert.equal(factLink(fact('prices.AAPL.returns.1m', 'get_price_history', { symbol: 'AAPL' })), '/data/historical?symbol=AAPL');
  assert.equal(factLink(fact('derived_quarterly.MSFT.revenue_growth_qoq', 'derive_fundamentals')), '/data/fundamentals?symbol=MSFT');
  assert.equal(factLink(fact('headlines.AMD.0', 'headlines')), '/data/news?symbol=AMD');
  assert.equal(factLink(fact('run:cdf59ef4.metrics.total_return', 'saved_work')), '/library/objects?type=reports');
  assert.equal(factLink(fact('tool.calculate.result', 'calculate')), null);
  assert.ok(isComputed(fact('derived_run:cdf59ef4.excess_total_return', 'derive_run')) && !isComputed(fact('prices.AAPL.last_close', 'get_price_history')));
});

test('answers keep their structure: headings, bullets, tables, paragraphs', () => {
  const text = 'TTWO is solvent but loss-making.\n\n### Key metrics\n\n| Metric | Value | What it says |\n|---|---|---|\n| Revenue | 6.66B [F1] | Growing fast |\n| Net margin | -4.5% [F2] | Loss-making |\n\n### Risks\n- Launch timing\n* Valuation\n\nUncertain: guidance.';
  assert.deepEqual(answerBlocks(text), [
    { kind: 'paragraph', text: 'TTWO is solvent but loss-making.' }, { kind: 'heading', text: 'Key metrics' },
    { kind: 'table', header: ['Metric', 'Value', 'What it says'], rows: [['Revenue', '6.66B [F1]', 'Growing fast'], ['Net margin', '-4.5% [F2]', 'Loss-making']] },
    { kind: 'heading', text: 'Risks' }, { kind: 'list', items: ['Launch timing', 'Valuation'] }, { kind: 'paragraph', text: 'Uncertain: guidance.' }]);
  assert.deepEqual(answerBlocks('Just one paragraph [F1].'), [{ kind: 'paragraph', text: 'Just one paragraph [F1].' }]);
});
