"use client";

import { KeyboardEvent, PointerEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { centerOn, fit, layout, toGraph, zoomAt, type Point, type View } from '../../lib/graph-layout';
import { GROUP_LABELS, relationDetail, relationTitle, TYPE_GROUP, TYPE_LABELS, type Neighborhood } from '../../lib/universe';

type Labels = 'auto' | 'all' | 'none';
const LABEL_MODES: Labels[] = ['auto', 'all', 'none'];
const LINK_LENGTH: Record<string, number> = { ISSUED_BY: 45, SHARE_CLASS_OF: 45, SERIES_OF: 50, IN_INDUSTRY: 60, IN_SECTOR: 60, HAS_OPTIONS: 40, HAS_EVENT: 55 };

interface Drag { kind: 'pan' | 'node'; id?: string; start: Point; origin: Point; moved: boolean }

/**
 * Interactive relationship graph: wheel or buttons to zoom, drag the background to pan, drag a node to pin it,
 * click to select, double-click to expand its links, hover to highlight neighbours. Keyboard: + − 0 and arrows.
 */
export function GraphView({ data, selected, onSelect, onExpand, hidden, onToggleGroup }: {
  data: Neighborhood; selected: string | null; onSelect: (id: string) => void; onExpand: (id: string) => void;
  hidden: Set<string>; onToggleGroup: (group: string) => void;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const surface = useRef<SVGSVGElement>(null);
  const positionsRef = useRef<Map<string, Point>>(new Map());
  const resetRef = useRef(false);
  const [size, setSize] = useState({ width: 800, height: 520 });
  const [view, setView] = useState<View>({ x: 400, y: 260, k: 1 });
  const [pinned, setPinned] = useState<Set<string>>(new Set());
  const [labels, setLabels] = useState<Labels>('auto');
  const [hover, setHover] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [moved, setMoved] = useState<Map<string, Point>>(new Map());
  const [full, setFull] = useState(false);
  const [layoutKey, setLayoutKey] = useState(0);

  const visible = useMemo(() => data.nodes.filter(node => node.id === data.center || !hidden.has(TYPE_GROUP[node.type] ?? 'issuer')), [data, hidden]);
  const ids = useMemo(() => new Set(visible.map(node => node.id)), [visible]);
  const edges = useMemo(() => data.edges.filter(edge => ids.has(edge.src) && ids.has(edge.dst)), [data, ids]);

  // Lay out when the graph changes; nodes already on screen start where they are.
  const positions = useMemo(() => {
    const next = layout(visible.map(node => node.id), edges.map(edge => ({ source: edge.src, target: edge.dst, length: LINK_LENGTH[edge.type] })),
      { previous: resetRef.current ? new Map() : positionsRef.current, pinned, center: data.center, spacing: 70 });
    resetRef.current = false;
    for (const [id, point] of moved) if (next.has(id)) next.set(id, point);
    return next;
  }, [visible, edges, data.center, layoutKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const placed = useMemo(() => { const out = new Map(positions); for (const [id, point] of moved) if (out.has(id)) out.set(id, point); return out; }, [positions, moved]);
  useEffect(() => { positionsRef.current = placed; }, [placed]);

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setSize({ width: Math.max(320, entry.contentRect.width), height: Math.max(320, entry.contentRect.height) }));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const fitAll = useCallback(() => setView(fit(placed.values(), size.width, size.height, 64)), [placed, size]);
  // Frame the graph whenever a new centre is loaded or the viewport changes size.
  useEffect(() => { setView(fit(positionsRef.current.values(), size.width, size.height, 64)); }, [data.center, size, layoutKey]);

  useEffect(() => {
    const element = surface.current;
    if (!element) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      const box = element.getBoundingClientRect();
      setView(current => zoomAt(current, Math.exp(-event.deltaY * (event.ctrlKey ? 0.01 : 0.0015)), { x: event.clientX - box.left, y: event.clientY - box.top }));
    };
    element.addEventListener('wheel', wheel, { passive: false });
    return () => element.removeEventListener('wheel', wheel);
  }, []);

  useEffect(() => {
    const change = () => setFull(document.fullscreenElement === frame.current);
    document.addEventListener('fullscreenchange', change);
    return () => document.removeEventListener('fullscreenchange', change);
  }, []);

  const local = (event: { clientX: number; clientY: number }): Point => {
    const box = surface.current!.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  };
  function down(event: PointerEvent<SVGElement>, id?: string) {
    event.stopPropagation();
    (event.currentTarget.ownerSVGElement ?? event.currentTarget as SVGSVGElement).setPointerCapture?.(event.pointerId);
    const start = local(event);
    setDrag(id ? { kind: 'node', id, start, origin: placed.get(id)!, moved: false } : { kind: 'pan', start, origin: { x: view.x, y: view.y }, moved: false });
  }
  function move(event: PointerEvent<SVGSVGElement>) {
    if (!drag) return;
    const point = local(event);
    const dx = point.x - drag.start.x, dy = point.y - drag.start.y;
    if (!drag.moved && Math.hypot(dx, dy) < 3) return;
    if (!drag.moved) setDrag({ ...drag, moved: true });
    if (drag.kind === 'pan') setView(current => ({ ...current, x: drag.origin.x + dx, y: drag.origin.y + dy }));
    else setMoved(current => new Map(current).set(drag.id!, { x: drag.origin.x + dx / view.k, y: drag.origin.y + dy / view.k }));
  }
  function up() {
    if (drag?.kind === 'node' && drag.id) {
      if (drag.moved) setPinned(current => new Set(current).add(drag.id!));
      else onSelect(drag.id);
    }
    setDrag(null);
  }

  const zoomBy = (factor: number) => setView(current => zoomAt(current, factor, { x: size.width / 2, y: size.height / 2 }));
  function key(event: KeyboardEvent<HTMLDivElement>) {
    const pan = 60;
    const actions: Record<string, () => void> = {
      '+': () => zoomBy(1.25), '=': () => zoomBy(1.25), '-': () => zoomBy(0.8), '0': fitAll,
      ArrowLeft: () => setView(v => ({ ...v, x: v.x + pan })), ArrowRight: () => setView(v => ({ ...v, x: v.x - pan })),
      ArrowUp: () => setView(v => ({ ...v, y: v.y + pan })), ArrowDown: () => setView(v => ({ ...v, y: v.y - pan })),
    };
    if (actions[event.key] && !(event.target instanceof HTMLButtonElement)) { event.preventDefault(); actions[event.key](); }
  }
  function relayout() { setPinned(new Set()); setMoved(new Map()); resetRef.current = true; setLayoutKey(value => value + 1); }
  function toggleFull() { if (document.fullscreenElement) void document.exitFullscreen(); else void frame.current?.requestFullscreen?.(); }

  const focus = hover ?? selected;
  const neighbours = useMemo(() => {
    if (!focus) return null;
    const out = new Set([focus]);
    for (const edge of edges) { if (edge.src === focus) out.add(edge.dst); if (edge.dst === focus) out.add(edge.src); }
    return out;
  }, [focus, edges]);
  const showLabel = (id: string, degree: number) => labels === 'all' || (labels === 'auto' && (view.k >= 0.9 || id === data.center || degree >= 4 || neighbours?.has(id)));
  const groups = useMemo(() => [...new Set(data.nodes.map(node => TYPE_GROUP[node.type] ?? 'issuer'))], [data]);
  const hovered = hover ? data.nodes.find(node => node.id === hover) : undefined;
  const hoveredEdges = hover ? edges.filter(edge => edge.src === hover || edge.dst === hover).slice(0, 4) : [];

  return <div ref={frame} className={`graph-frame ${full ? 'full' : ''}`} tabIndex={0} onKeyDown={key} aria-label="Relationship graph. Use plus and minus to zoom, zero to fit, arrow keys to pan.">
    <div className="graph-toolbar" role="toolbar" aria-label="Graph controls">
      <button type="button" className="icon-button" aria-label="Zoom in" title="Zoom in (+)" onClick={() => zoomBy(1.25)}>+</button>
      <button type="button" className="icon-button" aria-label="Zoom out" title="Zoom out (−)" onClick={() => zoomBy(0.8)}>−</button>
      <button type="button" className="icon-button wide" aria-label="Fit to view" title="Fit to view (0)" onClick={fitAll}>Fit</button>
      <button type="button" className="icon-button wide" aria-label="Center on selected" title="Center on the selected node" disabled={!selected || !placed.has(selected)}
        onClick={() => selected && placed.has(selected) && setView(current => centerOn(current, placed.get(selected)!, size.width, size.height))}>Center</button>
      <button type="button" className="icon-button wide" aria-label="Expand selected" title="Load the selected node's links (or double-click a node)" disabled={!selected}
        onClick={() => selected && onExpand(selected)}>Expand</button>
      <button type="button" className="icon-button wide" aria-label="Re-run layout" title="Unpin everything and lay out again" onClick={relayout}>Re-layout</button>
      <button type="button" className="icon-button wide" aria-label={`Labels: ${labels}`} title="Labels: auto (by zoom), all or none"
        onClick={() => setLabels(LABEL_MODES[(LABEL_MODES.indexOf(labels) + 1) % LABEL_MODES.length])}>Labels: {labels}</button>
      <button type="button" className="icon-button wide" aria-label={full ? 'Exit full screen' : 'Full screen'} onClick={toggleFull}>{full ? 'Exit full screen' : 'Full screen'}</button>
      <span className="graph-zoom" aria-live="polite">{Math.round(view.k * 100)}%</span>
    </div>
    <svg ref={surface} className={`graph-surface ${drag?.kind === 'pan' && drag.moved ? 'panning' : ''}`} width={size.width} height={size.height} role="img"
      aria-label={`Relationship graph around ${data.node?.label ?? data.center}: ${visible.length} nodes, ${edges.length} links`}
      onPointerDown={event => down(event)} onPointerMove={move} onPointerUp={up} onPointerLeave={() => setHover(null)}>
      <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
        {edges.map(edge => {
          const a = placed.get(edge.src), b = placed.get(edge.dst);
          if (!a || !b) return null;
          const lit = !neighbours || (neighbours.has(edge.src) && neighbours.has(edge.dst) && (edge.src === focus || edge.dst === focus));
          return <line key={`${edge.src}>${edge.dst}>${edge.type}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y}
            className={`graph-edge f-${edge.family ?? 'structure'} t-${edge.type.toLowerCase()} ${edge.weight !== null && edge.weight < 0 && edge.type !== 'MENTIONS' ? 'negative' : ''} ${lit ? '' : 'dim'}`}
            strokeWidth={(edge.type === 'CORRELATED' || edge.type === 'COINTEGRATED' ? 1 + Math.abs(edge.weight ?? 0) * 2 : 1) / Math.sqrt(view.k)} />;
        })}
        {visible.map(node => {
          const point = placed.get(node.id);
          if (!point) return null;
          const degree = node.degree ?? 1;
          const radius = node.id === data.center ? 13 : Math.min(11, 4.5 + Math.sqrt(degree) * 1.6);
          const lit = !neighbours || neighbours.has(node.id);
          return <g key={node.id} transform={`translate(${point.x},${point.y})`} className={`graph-node g-${TYPE_GROUP[node.type] ?? 'issuer'} ${lit ? '' : 'dim'} ${node.id === selected ? 'selected' : ''} ${pinned.has(node.id) ? 'pinned' : ''}`}
            onPointerDown={event => down(event, node.id)} onPointerEnter={() => setHover(node.id)} onPointerLeave={() => setHover(null)}
            onDoubleClick={event => { event.stopPropagation(); onExpand(node.id); }}>
            <circle r={radius / Math.max(0.6, Math.sqrt(view.k))} />
            {node.id === data.center && <circle className="graph-center-ring" r={(radius + 4) / Math.max(0.6, Math.sqrt(view.k))} />}
            {showLabel(node.id, degree) && <text y={-(radius + 5) / Math.max(0.6, Math.sqrt(view.k))} fontSize={11 / view.k}>{node.label.length > 32 ? `${node.label.slice(0, 30)}…` : node.label}</text>}
          </g>;
        })}
      </g>
    </svg>
    {hovered && <div className="graph-tooltip" role="status">
      <strong>{hovered.label}</strong><span>{TYPE_LABELS[hovered.type] ?? hovered.type} · {hovered.id}</span>
      {hoveredEdges.map(edge => <span key={`${edge.src}${edge.dst}${edge.type}`}>{relationTitle(edge.type, edge.src === hover ? 'out' : 'in')}{relationDetail(edge.type, edge.weight, edge.props) ? ` · ${relationDetail(edge.type, edge.weight, edge.props)}` : ''}</span>)}
      <small>Click to inspect · double-click to expand · drag to pin</small>
    </div>}
    <div className="graph-legend" role="group" aria-label="Show or hide node kinds">
      {groups.map(group => <button key={group} type="button" className={`legend-chip g-${group} ${hidden.has(group) ? 'off' : ''}`} aria-pressed={!hidden.has(group)}
        onClick={() => onToggleGroup(group)}><i aria-hidden="true" />{GROUP_LABELS[group] ?? group}</button>)}
      {pinned.size > 0 && <button type="button" className="legend-chip" onClick={() => { setPinned(new Set()); }}>Unpin {pinned.size}</button>}
    </div>
  </div>;
}
