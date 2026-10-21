/** Force-directed layout and pan/zoom math for the universe graph. Pure functions for unit testing. */

export interface Point { x: number; y: number }
export interface View { x: number; y: number; k: number }
export interface LayoutLink { source: string; target: string; length?: number }

export const MIN_ZOOM = 0.15;
export const MAX_ZOOM = 6;

/** Stable pseudo-random number in [0, 1) from a string, so the same graph always lays out the same way. */
export function hash(text: string): number {
  let value = 2166136261;
  for (let i = 0; i < text.length; i += 1) { value ^= text.charCodeAt(i); value = Math.imul(value, 16777619); }
  return ((value >>> 0) % 100000) / 100000;
}

/**
 * Lays nodes out with repulsion between every pair, springs along links and a pull to the centre.
 * Nodes in `previous` start where they were (and new ones next to a linked neighbour), so expanding
 * a node only nudges the existing picture. Nodes in `pinned` never move.
 */
export function layout(ids: string[], links: LayoutLink[], options: {
  previous?: Map<string, Point>; pinned?: Set<string>; iterations?: number; spacing?: number; center?: string;
} = {}): Map<string, Point> {
  const { previous = new Map(), pinned = new Set<string>(), iterations = 300, spacing = 70, center } = options;
  const index = new Map(ids.map((id, i) => [id, i]));
  const xs = new Float64Array(ids.length), ys = new Float64Array(ids.length);
  const neighbours = new Map<string, string[]>();
  for (const link of links) {
    neighbours.set(link.source, [...(neighbours.get(link.source) ?? []), link.target]);
    neighbours.set(link.target, [...(neighbours.get(link.target) ?? []), link.source]);
  }
  ids.forEach((id, i) => {
    const known = previous.get(id);
    if (known) { xs[i] = known.x; ys[i] = known.y; return; }
    const anchor = (neighbours.get(id) ?? []).map(other => previous.get(other)).find(Boolean);
    const angle = hash(id) * Math.PI * 2, radius = anchor ? spacing * 0.6 : spacing * (1 + 3 * hash(`${id}r`));
    xs[i] = (anchor?.x ?? 0) + Math.cos(angle) * radius;
    ys[i] = (anchor?.y ?? 0) + Math.sin(angle) * radius;
  });
  const fixed = ids.map(id => pinned.has(id) || (id === center && !previous.has(id)));
  const centerIndex = center !== undefined ? index.get(center) : undefined;
  if (centerIndex !== undefined && !previous.has(center!)) { xs[centerIndex] = 0; ys[centerIndex] = 0; }
  const pairs = links.map(link => [index.get(link.source), index.get(link.target), link.length ?? spacing] as const)
    .filter((pair): pair is readonly [number, number, number] => pair[0] !== undefined && pair[1] !== undefined && pair[0] !== pair[1]);
  const settled = previous.size > 0 ? 0.35 : 1;  // an expanded graph only needs to settle
  const steps = Math.max(1, Math.round(iterations * settled));
  const dx = new Float64Array(ids.length), dy = new Float64Array(ids.length);
  for (let step = 0; step < steps; step += 1) {
    const temperature = spacing * 0.6 * (1 - step / steps) + 0.5;
    dx.fill(0); dy.fill(0);
    for (let i = 0; i < ids.length; i += 1) {
      for (let j = i + 1; j < ids.length; j += 1) {
        let ddx = xs[i] - xs[j], ddy = ys[i] - ys[j];
        let distance2 = ddx * ddx + ddy * ddy;
        if (distance2 < 0.01) { ddx = hash(ids[i]) - 0.5; ddy = hash(ids[j]) - 0.5; distance2 = 0.01; }
        const force = (spacing * spacing) / distance2;
        dx[i] += ddx * force; dy[i] += ddy * force; dx[j] -= ddx * force; dy[j] -= ddy * force;
      }
    }
    for (const [a, b, length] of pairs) {
      const ddx = xs[a] - xs[b], ddy = ys[a] - ys[b];
      const distance = Math.sqrt(ddx * ddx + ddy * ddy) || 0.1;
      const force = (distance - length) / distance * 0.5;
      dx[a] -= ddx * force; dy[a] -= ddy * force; dx[b] += ddx * force; dy[b] += ddy * force;
    }
    for (let i = 0; i < ids.length; i += 1) {
      if (fixed[i]) continue;
      dx[i] -= xs[i] * 0.02; dy[i] -= ys[i] * 0.02;  // gravity keeps disconnected pieces on screen
      const move = Math.sqrt(dx[i] * dx[i] + dy[i] * dy[i]);
      if (move > 0) { const limited = Math.min(move, temperature); xs[i] += dx[i] / move * limited; ys[i] += dy[i] / move * limited; }
    }
  }
  return new Map(ids.map((id, i) => [id, { x: xs[i], y: ys[i] }]));
}

export const clampZoom = (k: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, k));

/** The view that fits every point in a width × height viewport with padding. */
export function fit(points: Iterable<Point>, width: number, height: number, padding = 48): View {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const point of points) { minX = Math.min(minX, point.x); minY = Math.min(minY, point.y); maxX = Math.max(maxX, point.x); maxY = Math.max(maxY, point.y); }
  if (!Number.isFinite(minX)) return { x: width / 2, y: height / 2, k: 1 };
  const k = clampZoom(Math.min((width - padding * 2) / Math.max(maxX - minX, 1), (height - padding * 2) / Math.max(maxY - minY, 1), 2));
  return { k, x: width / 2 - k * (minX + maxX) / 2, y: height / 2 - k * (minY + maxY) / 2 };
}

/** Zoom by `factor` keeping the screen point `at` fixed (the cursor for wheel zoom, the centre for buttons). */
export function zoomAt(view: View, factor: number, at: Point): View {
  const k = clampZoom(view.k * factor);
  const ratio = k / view.k;
  return { k, x: at.x - (at.x - view.x) * ratio, y: at.y - (at.y - view.y) * ratio };
}

/** Screen position → graph position. */
export function toGraph(view: View, point: Point): Point {
  return { x: (point.x - view.x) / view.k, y: (point.y - view.y) / view.k };
}

/** The view that puts a graph point at the centre of the viewport, keeping the zoom. */
export function centerOn(view: View, point: Point, width: number, height: number): View {
  return { k: view.k, x: width / 2 - point.x * view.k, y: height / 2 - point.y * view.k };
}
