import assert from 'node:assert/strict';
import { test } from 'node:test';
import { hardware, inlineMarks, parseMarkdown, savePayload, slug, stripAnsi, trainingSnippet, type Cell } from './notebook.ts';

test('notebook helpers: tracebacks, saves, hardware labels, set names, snippets and markdown', () => {
  assert.equal(stripAnsi('\u001b[0;31mZeroDivisionError\u001b[0m: division by zero'), 'ZeroDivisionError: division by zero');
  const cell: Cell = { id: 'a', type: 'code', source: 'x', outputs: [{ output_type: 'stream', name: 'stdout', text: 'big' }], execution_count: 3 };
  assert.deepEqual(savePayload([cell]), [{ id: 'a', type: 'code', source: 'x' }]);
  assert.equal(hardware({ environment: { gpu: 'Tesla T4, 15360 MiB', memory_gb: 12.7, python: '3.11.13', cpus: 2 } }), 'GPU Tesla T4, 15360 MiB · 12.7 GB RAM · Python 3.11.13');
  assert.equal(hardware({ environment: { gpu: null, cpus: 10, memory_gb: 16 } }), '10 CPUs · no GPU · 16 GB RAM');
  assert.equal(hardware({ environment: null }), '');
  assert.equal(slug('AAPL Direction model!'), 'aapl-direction-model');
  assert.match(trainingSnippet('aapl-direction', 'regression'), /qt\.load\("aapl-direction"\)[\s\S]*Regressor/);
  assert.deepEqual(parseMarkdown('# Title\nSome `code` and\n**bold** text\n\n- one\n- two\n```\nx = 1\n```'), [
    { kind: 'heading', level: 1, text: 'Title' }, { kind: 'paragraph', text: 'Some `code` and **bold** text' },
    { kind: 'list', items: ['one', 'two'] }, { kind: 'code', text: 'x = 1' }]);
  assert.deepEqual(inlineMarks('a `b` **c**'), [{ text: 'a ', mark: '' }, { text: 'b', mark: 'code' }, { text: ' ', mark: '' }, { text: 'c', mark: 'bold' }]);
});
