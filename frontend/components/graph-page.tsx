"use client";

import Link from 'next/link';
import { FormEvent, useEffect, useMemo, useState } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/modules/networkgraph.src.js';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { api } from '../lib/api';
import { useChartColors, type ChartColors } from '../lib/chart-theme';
import { errorMessage } from '../lib/format';
import { EDGE_LABELS, symbolOf, weightLabel, type GraphEdge, type GraphNode, type GraphStats, type Neighborhood } from '../lib/graph';
import { SYMBOL_PATTERN } from '../lib/nav';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';

const NODE_COLORS: Record<string, keyof ChartColors> = {
  stock: 'series1', etf: 'series2', index: 'series2', crypto: 'series2', macro: 'series2', industry: 'series3', sector: 'series3',
  article: 'muted', social: 'muted', event: 'down', options: 'series2', book: 'up', strategy: 'up',
};
const FILTERS = [['prices', 'Price relations', ['CORRELATED', 'COINTEGRATED', 'BETA_TO']], ['industry', 'Industry', ['IN_INDUSTRY', 'IN_SECTOR']],
  ['news', 'News & social', ['MENTIONS', 'CO_MENTIONED']], ['events', 'Events', ['HAS_EVENT']], ['options', 'Options', ['HAS_OPTIONS', 'OPTION_ON']],
  ['portfolio', 'Books & strategies', ['HOLDS', 'TRADES', 'READS']]] as const;
type Filter = typeof FILTERS[number][0];

function NetworkChart({ data, onSelect }: { data: Neighborhood; onSelect: (id: string) => void }) {
  const colors = useChartColors();
  const options = useMemo<ChartOptions>(() => ({
    chart: { type: 'networkgraph', backgroundColor: 'transparent', animation: false, height: 520, style: { fontFamily: colors.font } },
    title: { text: undefined },
    accessibility: { description: `Relationships around ${data.center}` },
    tooltip: {
      backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink },
      formatter() {
        const point = this as unknown as { id?: string; name?: string; from?: string; to?: string; options?: { custom?: string } };
        return point.from ? `${point.from} → ${point.to}<br/>${point.options?.custom ?? ''}` : `<b>${point.name}</b><br/>${point.id}`;
      },
    },
    plotOptions: {
      networkgraph: {
        layoutAlgorithm: { enableSimulation: false, integration: 'verlet', linkLength: 90, maxIterations: 300 },
        dataLabels: { enabled: true, linkFormat: '', style: { color: colors.ink, textOutline: 'none', fontSize: '10px', fontWeight: 'normal' } },
        point: { events: { click() { const id = (this as unknown as { id?: string }).id; if (id) onSelect(id); } } },
        cursor: 'pointer',
      },
    },
    series: [{
      type: 'networkgraph', name: 'Relationships',
      nodes: data.nodes.map(node => ({
        id: node.id, name: node.label.length > 28 ? `${node.label.slice(0, 26)}…` : node.label,
        color: colors[NODE_COLORS[node.type] ?? 'muted'],
        marker: { radius: node.id === data.center ? 14 : Math.min(11, 4 + (node.degree ?? 1)) },
      })),
      data: data.edges.map(edge => ({
        from: edge.src, to: edge.dst, custom: `${EDGE_LABELS[edge.type] ?? edge.type} ${weightLabel(edge)}`,
        color: edge.weight !== null && edge.weight < 0 && edge.type !== 'MENTIONS' ? colors.down : edge.type === 'COINTEGRATED' ? colors.up : colors.line,
        width: edge.type === 'COINTEGRATED' || edge.type === 'CORRELATED' ? 1 + Math.abs(edge.weight ?? 0) * 2 : 1,
      })),
    }],
  }) as ChartOptions, [data, colors, onSelect]);
  return <div className="research-chart graph-chart" role="figure" aria-label={`Relationship graph around ${data.center}`}>
    <Chart options={options} containerProps={{ className: 'research-chart-container' }} />
  </div>;
}

function NodeLinks({ node }: { node: GraphNode }) {
  const symbol = symbolOf(node.id);
  const url = typeof node.props.url === 'string' ? node.props.url : null;
  return <div className="news-tags wrap">
    {symbol && <>
      <Link className="chip" href={`/data/news?symbol=${encodeURIComponent(symbol)}`}>News & social</Link>
      <Link className="chip" href={`/data/fundamentals?symbol=${encodeURIComponent(symbol)}`}>Fundamentals</Link>
      <Link className="chip" href={`/data/events?symbol=${encodeURIComponent(symbol)}`}>Events</Link>
      <Link className="chip" href={`/data/options?symbol=${encodeURIComponent(symbol)}`}>Options</Link>
    </>}
    {url && <a className="chip" href={url} target="_blank" rel="noreferrer">Open source ↗</a>}
  </div>;
}

function propValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') return Math.abs(value) >= 1e6 ? value.toExponential(3) : String(Math.round(value * 10000) / 10000);
  if (Array.isArray(value)) return value.join(', ') || '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

export function GraphPage() {
  const [symbol, setSymbol] = useState('AAPL');
  const [depth, setDepth] = useState(1);
  const [filters, setFilters] = useState<Set<Filter>>(new Set(FILTERS.map(item => item[0])));
  const [data, setData] = useState<Neighborhood | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [stats, setStats] = useState<GraphStats | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  const types = FILTERS.filter(item => filters.has(item[0])).flatMap(item => item[2]);

  async function load(target: string, center?: string) {
    setBusy('Loading…'); setError('');
    const query = `depth=${depth}&types=${types.join(',')}`;
    try {
      const path = center && !symbolOf(center) ? `v1/graph/node/${encodeURIComponent(center)}` : `v1/graph/${encodeURIComponent(symbolOf(center ?? '') ?? target)}`;
      const found = await api<Neighborhood>(`${path}?${query}`);
      setData(found); setSelected(found.center);
    } catch (failure) { setData(null); setError(errorMessage(failure, 'Unable to load the graph.')); }
    finally { setBusy(''); }
    api<GraphStats>('v1/graph/stats').then(setStats).catch(() => setStats(null));
  }

  async function build() {
    setBusy('Building graph…'); setError('');
    try {
      const job = await api<{ id: string }>('v1/graph/build', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ symbols: [symbol] }) });
      for (let attempt = 0; attempt < 240; attempt += 1) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const state = await api<{ status: string; error: string | null; stage?: string }>(`v1/graph/jobs/${job.id}`);
        if (state.status === 'succeeded') break;
        if (state.status === 'failed' || state.status === 'cancelled') throw new Error(state.error ?? 'graph build failed');
        setBusy(state.stage?.startsWith('graph: ') ? `Building · ${state.stage.slice(7)}…` : 'Building graph…');
      }
      await load(symbol);
    } catch (failure) { setError(errorMessage(failure, 'Unable to build the graph.')); setBusy(''); }
  }

  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) { setSymbol(requested.toUpperCase().slice(0, 20)); void load(requested.toUpperCase().slice(0, 20)); }
    else api<GraphStats>('v1/graph/stats').then(setStats).catch(() => setStats(null));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const nodes = useMemo(() => new Map((data?.nodes ?? []).map(node => [node.id, node])), [data]);
  const focus = selected ? nodes.get(selected) : undefined;
  const groups = useMemo(() => {
    const out = new Map<string, GraphEdge[]>();
    for (const edge of data?.edges ?? []) {
      if (!selected || (edge.src !== selected && edge.dst !== selected)) continue;
      out.set(edge.type, [...(out.get(edge.type) ?? []), edge]);
    }
    for (const list of out.values()) list.sort((a, b) => Math.abs(b.weight ?? 0) - Math.abs(a.weight ?? 0));
    return [...out.entries()];
  }, [data, selected]);
  const count = (kind: string) => data?.nodes.filter(node => node.type === kind).length ?? 0;
  const peers = (data?.edges ?? []).filter(edge => edge.type === 'CORRELATED' || edge.type === 'COINTEGRATED').length;

  return <div className="data-layout">
    <Panel className="data-config" title="Relationships" subtitle="How a stock connects to industries, price pairs, news, events, options, books and strategies">
      <form className="form-body" onSubmit={(event: FormEvent) => { event.preventDefault(); void load(symbol); }}>
        <label>Symbol<input value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} required disabled={!!busy} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>
        <label>Depth<select aria-label="Depth" value={depth} onChange={e => setDepth(Number(e.target.value))}><option value={1}>Direct links</option><option value={2}>Two hops</option><option value={3}>Three hops</option></select></label>
        <fieldset className="check-list"><legend>Relationships</legend>
          {FILTERS.map(([key, label]) => <label key={key} className="check"><input type="checkbox" checked={filters.has(key)} onChange={e => {
            const next = new Set(filters); if (e.target.checked) next.add(key); else next.delete(key); setFilters(next);
          }} />{label}</label>)}
        </fieldset>
        <button className="primary" type="submit" disabled={!!busy || !types.length}>{busy === 'Loading…' ? busy : 'Show graph'}<span aria-hidden="true">↗</span></button>
        <button type="button" className="text-button" disabled={!!busy} onClick={() => void build()}>{busy.startsWith('Building') ? busy : `Build / refresh around ${symbol || 'symbol'}`}</button>
        <p className="fineprint">A build links the symbol, your watchlist, holdings, armed strategies and co-mentioned names: SEC industry, 1-year correlation, cointegration and beta, news and social, earnings and 8-K events, options metrics. Runs in the background.</p>
        {stats && <p className="fineprint">{stats.engine === 'neo4j' ? 'Neo4j' : 'Kùzu (embedded)'} · {Object.values(stats.nodes).reduce((a, b) => a + b, 0)} nodes · {Object.values(stats.edges).reduce((a, b) => a + b, 0)} links{stats.updated_at ? ` · updated ${stats.updated_at.slice(0, 16).replace('T', ' ')}` : ''}</p>}
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Graph request failed">{error}</ErrorBanner>}
      {data && data.node ? <>
        <div className="results-heading"><div><span className="section-label">{data.node.type} · {data.center}</span><h2>{data.node.label}</h2></div></div>
        <div className="metrics-grid">
          <KpiTile label="Linked nodes" value={String(data.nodes.length - 1)} detail={`${data.edges.length} links within ${depth} hop${depth > 1 ? 's' : ''}`} />
          <KpiTile label="Price peers" value={String(peers)} detail="Correlated or cointegrated" />
          <KpiTile label="Industry" value={data.nodes.find(node => node.type === 'industry')?.label ?? '—'} detail={data.nodes.find(node => node.type === 'sector')?.label ?? 'SEC classification'} />
          <KpiTile label="News & events" value={`${count('article') + count('social')} · ${count('event')}`} detail="Articles/social · events" />
        </div>
        <Panel title="Graph" subtitle="Click a node to inspect it; double-check before acting on a link: correlation is not causation">
          <NetworkChart data={data} onSelect={setSelected} />
        </Panel>
        {focus && <div className="two-column">
          <Panel title={focus.label} subtitle={`${focus.type} · ${focus.id}`} actions={focus.id !== data.center ? <button className="text-button" type="button" onClick={() => void load(symbol, focus.id)}>Center here</button> : undefined}>
            <NodeLinks node={focus} />
            <div className="table-scroll"><table className="graph-props"><tbody>{Object.entries(focus.props).filter(([key]) => key !== 'url').map(([key, value]) =>
              <tr key={key}><th>{key.replace(/_/g, ' ')}</th><td>{propValue(value)}</td></tr>)}</tbody></table></div>
            {!Object.keys(focus.props).length && <p className="empty-small">No properties yet. Build the graph to fill them in.</p>}
          </Panel>
          <Panel title="Links" subtitle="Grouped by relationship, strongest first">
            {groups.map(([type, edges]) => <div key={type} className="graph-group"><h4>{EDGE_LABELS[type] ?? type} <span className="subtle-badge">{edges.length}</span></h4>
              <ul className="plain-list">{edges.slice(0, 12).map(edge => {
                const other = nodes.get(edge.src === focus.id ? edge.dst : edge.src);
                return <li key={`${edge.src}-${edge.dst}-${edge.type}`}><button type="button" className="text-link" onClick={() => setSelected(other?.id ?? null)}>{other?.label ?? edge.dst}</button>
                  <span className="subtle">{weightLabel(edge)}{edge.type === 'COINTEGRATED' && edge.props.half_life_days ? ` · half-life ${edge.props.half_life_days}d · hedge ${edge.props.hedge_ratio}` : ''}</span></li>;
              })}</ul></div>)}
            {!groups.length && <p className="empty-small">No links for this node with the current filters.</p>}
          </Panel>
        </div>}
      </> : !error && <EmptyState title={data ? `${data.center} is not in the graph yet.` : 'See how everything connects.'}>
        {data ? 'Use “Build / refresh” to link it to its industry, price peers, news, events and options.' : 'Industries, correlated and cointegrated pairs, beta to the market, co-mentions in news and social posts, earnings and filings, options metrics, and your books and strategies, in one graph.'}
      </EmptyState>}
    </div>
  </div>;
}
