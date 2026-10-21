import assert from 'node:assert/strict';
import { test } from 'node:test';
import { centerOn, fit, layout, MAX_ZOOM, MIN_ZOOM, toGraph, zoomAt } from './graph-layout.ts';

const distance = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(a.x - b.x, a.y - b.y);

test('layout is deterministic, keeps the centre fixed and pulls linked nodes closer than unlinked ones', () => {
  const ids = ['c', 'a', 'b', 'x', 'y', 'z'];
  const links = [{ source: 'c', target: 'a' }, { source: 'c', target: 'b' }, { source: 'a', target: 'b' }, { source: 'x', target: 'y' }];
  const first = layout(ids, links, { center: 'c' });
  assert.deepEqual(layout(ids, links, { center: 'c' }), first);
  assert.deepEqual(first.get('c'), { x: 0, y: 0 });
  assert.ok(distance(first.get('a')!, first.get('b')!) < distance(first.get('a')!, first.get('z')!));
  for (const point of first.values()) assert.ok(Number.isFinite(point.x) && Number.isFinite(point.y));
});

test('expanding keeps existing nodes near where they were and places new ones by their neighbour', () => {
  const before = layout(['c', 'a', 'b'], [{ source: 'c', target: 'a' }, { source: 'c', target: 'b' }], { center: 'c' });
  const pinned = new Set(['b']);
  const after = layout(['c', 'a', 'b', 'n1', 'n2'], [{ source: 'c', target: 'a' }, { source: 'c', target: 'b' }, { source: 'a', target: 'n1' }, { source: 'a', target: 'n2' }],
    { center: 'c', previous: before, pinned });
  assert.deepEqual(after.get('b'), before.get('b'), 'pinned nodes do not move');
  assert.ok(distance(after.get('a')!, before.get('a')!) < 80);
  assert.ok(distance(after.get('n1')!, after.get('a')!) < distance(after.get('n1')!, after.get('b')!));
});

test('zoom keeps the point under the cursor fixed, is clamped, and fit frames every node', () => {
  const view = { x: 100, y: 50, k: 1 };
  const cursor = { x: 300, y: 200 };
  const zoomed = zoomAt(view, 2, cursor);
  assert.deepEqual(toGraph(zoomed, cursor), toGraph(view, cursor));
  assert.equal(zoomAt(view, 1000, cursor).k, MAX_ZOOM);
  assert.equal(zoomAt(view, 0.0001, cursor).k, MIN_ZOOM);
  const framed = fit([{ x: -100, y: -50 }, { x: 300, y: 150 }], 800, 400, 40);
  for (const point of [{ x: -100, y: -50 }, { x: 300, y: 150 }]) {
    const screen = { x: point.x * framed.k + framed.x, y: point.y * framed.k + framed.y };
    assert.ok(screen.x >= 39.9 && screen.x <= 760.1 && screen.y >= 39.9 && screen.y <= 360.1);
  }
  const centered = centerOn(framed, { x: 10, y: 20 }, 800, 400);
  assert.deepEqual(toGraph(centered, { x: 400, y: 200 }), { x: 10, y: 20 });
});
