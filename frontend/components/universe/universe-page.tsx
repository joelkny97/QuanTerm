"use client";

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../../lib/api';
import { errorMessage } from '../../lib/format';
import {
  compactMoney, compactNumber, sectionOf, SECTION_LABELS, symbolOf, TYPE_LABELS, universeHref,
  type Entity, type Neighborhood, type RelationGroup, type Section, type UniverseNode, type UniverseStats,
} from '../../lib/universe';
import { EmptyState, ErrorBanner, KpiTile } from '../ui/feedback';
import { Panel } from '../ui/panel';
import { ButtonTabs } from '../ui/tabs';
import { GraphView } from './graph-view';
import { LeadershipSection, RelationTable, SupplySection } from './sections';

const FILTERS: [string, string, string[]][] = [
  ['structure', 'Issuers, subsidiaries & industries', ['ISSUED_BY', 'SHARE_CLASS_OF', 'SERIES_OF', 'SUBSIDIARY_OF', 'IN_INDUSTRY', 'IN_SECTOR']],
  ['leadership', 'Board, executives & owners', ['BOARD_MEMBER_OF', 'EXECUTIVE_OF', 'OWNS_STAKE', 'INSIDER_OF']],
  ['supply', 'Suppliers, customers & peers', ['SUPPLIES', 'COMPETES_WITH', 'PARTNER_OF']],
  ['ownership', 'Managers & funds', ['HOLDS', 'FUND_HOLDS']],
  ['market', 'Price relations & options', ['CORRELATED', 'COINTEGRATED', 'BETA_TO', 'HAS_OPTIONS']],
  ['news', 'News, social & events', ['MENTIONS', 'CO_MENTIONED', 'HAS_EVENT']],
  ['portfolio', 'Books & strategies', ['BOOK_HOLDS', 'TRADES', 'READS']],
];
const IDENTIFIER_LABELS: Record<string, string> = { ticker: 'Ticker', cik: 'CIK', cusip: 'CUSIP', isin: 'ISIN', lei: 'LEI', series: 'Series', class: 'Class', ein: 'EIN' };
const HIDDEN_PROPS = new Set(['fundamentals', 'tickers', 'description', 'manager']);
const DEFAULT_FILTERS = ['structure', 'leadership', 'supply', 'ownership', 'market', 'news', 'portfolio'];  // references (filings) are listed, not drawn

function propValue(key: string, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'number') return /value|assets|revenue|income/.test(key) ? compactMoney(value) : /shares|count|positions/.test(key) ? compactNumber(value) : String(Math.round(value * 10000) / 10000);
  if (Array.isArray(value)) return value.join(', ') || '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function Tiles({ entity }: { entity: Entity }) {
  const { node, relations } = entity;
  const count = (type: string, direction: 'in' | 'out') => relations.find(group => group.type === type && group.direction === direction)?.count ?? 0;
  const props = node.props;
  const fundamentals = (props.fundamentals ?? {}) as Record<string, number | string>;
  const tiles: [string, string, string?][] = [];
  if (['company', 'trust', 'entity'].includes(node.type)) {
    if (props.sector || props.industry) tiles.push(['Sector', String(props.sector ?? '—'), String(props.industry ?? '')]);
    if (fundamentals.revenue !== undefined) tiles.push(['Revenue', compactMoney(fundamentals.revenue), `${fundamentals.period ?? ''} · net income ${compactMoney(fundamentals.net_income)}`]);
    const leaders = count('BOARD_MEMBER_OF', 'in') + count('EXECUTIVE_OF', 'in');
    if (leaders) tiles.push(['Leadership', `${count('BOARD_MEMBER_OF', 'in')} board · ${count('EXECUTIVE_OF', 'in')} exec`, 'Directors and executives on file']);
    const chain = count('SUPPLIES', 'in') + count('SUPPLIES', 'out');
    if (chain) tiles.push(['Supply chain', `${count('SUPPLIES', 'in')} up · ${count('SUPPLIES', 'out')} down`, 'Suppliers and customers disclosed']);
    const holders = count('HOLDS', 'in') + count('FUND_HOLDS', 'in');
    if (holders) tiles.push(['Holders', String(holders), `${count('HOLDS', 'in')} 13F managers · ${count('FUND_HOLDS', 'in')} funds tracked`]);
  }
  if (props.manager || node.type === 'manager') tiles.push(['13F portfolio', compactMoney(props.reported_value_13f), `${compactNumber(props.positions_13f)} positions · ${props.period_13f ?? ''}`]);
  if (props.fundamentals === undefined && tiles.length < 4 && ['company', 'trust'].includes(node.type) && count('SUBSIDIARY_OF', 'in')) tiles.push(['Subsidiaries', String(count('SUBSIDIARY_OF', 'in')), 'Exhibit 21']);
  if (node.type === 'person') tiles.push(['Roles', String(relations.filter(group => group.direction === 'out').reduce((total, group) => total + group.count, 0)), 'Boards, offices and 10% stakes']);
  if (node.type === 'fund') tiles.push(['Net assets', compactMoney(props.net_assets), `${compactNumber(props.holdings_count)} holdings · ${props.period ?? ''}`], ['Trust', String(props.trust ?? '—')]);
  if (['stock', 'etf', 'mutual_fund', 'index', 'crypto'].includes(node.type)) tiles.push(['Exchange', String(props.exchange ?? '—'), String(props.issuer ?? '')]);
  return tiles.length ? <div className="metrics-grid">{tiles.slice(0, 4).map(([label, value, detail]) => <KpiTile key={label} label={label} value={value} detail={detail || undefined} />)}</div> : null;
}

interface BuildResult { universe: string[]; built?: Record<string, string[]>; steps: Record<string, { skipped?: string; up_to_date?: number }> }

/** "Built 1 new symbol (ACME) · 5 already up to date" from a build job's result. */
export function buildSummary(result?: BuildResult): string {
  if (!result) return '';
  const built = Object.keys(result.built ?? {});
  const fresh = result.universe.length - built.length;
  if (!built.length) return `Everything was already up to date (${result.universe.length} symbols). Tick “Rebuild everything” to refetch.`;
  return `Built ${built.length} symbol${built.length === 1 ? '' : 's'} (${built.slice(0, 6).join(', ')}${built.length > 6 ? '…' : ''})${fresh > 0 ? ` · ${fresh} already up to date` : ''}.`;
}

export function UniversePage() {
  const router = useRouter();
  const params = useSearchParams();
  const requested = params.get('id') ?? params.get('q') ?? '';
  const [query, setQuery] = useState(requested);
  const [suggestions, setSuggestions] = useState<UniverseNode[]>([]);
  const [entity, setEntity] = useState<Entity | null>(null);
  const [graph, setGraph] = useState<Neighborhood | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [depth, setDepth] = useState(1);
  const [filters, setFilters] = useState<Set<string>>(new Set(DEFAULT_FILTERS));
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [section, setSection] = useState<Section>('overview');
  const [stats, setStats] = useState<UniverseStats | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [missing, setMissing] = useState('');
  const [refresh, setRefresh] = useState(false);
  const [note, setNote] = useState('');

  const types = FILTERS.filter(item => filters.has(item[0])).flatMap(item => item[2]);
  const loadStats = useCallback(() => api<UniverseStats>('v1/universe/stats').then(setStats).catch(() => setStats(null)), []);

  const load = useCallback(async (key: string) => {
    setBusy('Loading…'); setError(''); setMissing('');
    try {
      const found = await api<Entity>(`v1/universe/entity/${encodeURIComponent(key)}`);
      const around = await api<Neighborhood>(`v1/universe/graph/${encodeURIComponent(found.uid)}?depth=${depth}&per_node=12&types=${types.join(',')}`);
      setEntity(found); setGraph(around); setSelected(found.uid); setQuery(found.node.label);
      setSection('overview');
    } catch (failure) {
      setEntity(null); setGraph(null);
      const message = errorMessage(failure, 'Unable to load this entity.');
      if (/not in the universe/.test(message)) setMissing(key); else setError(message);
    } finally { setBusy(''); }
    void loadStats();
  }, [depth, types.join(','), loadStats]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (requested) void load(requested); else void loadStats(); }, [requested]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const text = query.trim();
    if (text.length < 2 || text === entity?.node.label) { setSuggestions([]); return; }
    const timer = setTimeout(() => api<{ results: UniverseNode[] }>(`v1/universe/search?q=${encodeURIComponent(text)}&limit=8`)
      .then(result => setSuggestions(result.results)).catch(() => setSuggestions([])), 200);
    return () => clearTimeout(timer);
  }, [query, entity]);

  const open = (id: string) => { setSuggestions([]); router.push(universeHref(id)); };

  async function expand(id: string) {
    if (!graph) return;
    try {
      const more = await api<Neighborhood>(`v1/universe/graph/${encodeURIComponent(id)}?depth=1&per_node=10&types=${types.join(',')}`);
      const nodes = new Map(graph.nodes.map(node => [node.id, node]));
      for (const node of more.nodes) if (!nodes.has(node.id)) nodes.set(node.id, { ...node, hop: (nodes.get(id)?.hop ?? 0) + 1 });
      const edges = new Map(graph.edges.map(edge => [`${edge.src}>${edge.dst}>${edge.type}`, edge]));
      for (const edge of more.edges) edges.set(`${edge.src}>${edge.dst}>${edge.type}`, edge);
      const degree = new Map<string, number>();
      for (const edge of edges.values()) { degree.set(edge.src, (degree.get(edge.src) ?? 0) + 1); degree.set(edge.dst, (degree.get(edge.dst) ?? 0) + 1); }
      setGraph({ ...graph, nodes: [...nodes.values()].map(node => ({ ...node, degree: degree.get(node.id) ?? 0 })), edges: [...edges.values()] });
      setSelected(id);
    } catch (failure) { setError(errorMessage(failure, 'Unable to expand this node.')); }
  }

  async function build(symbol: string) {
    setBusy('Building universe…'); setError(''); setNote('');
    try {
      const job = await api<{ id: string }>('v1/universe/build', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ symbols: symbol ? [symbol] : [], refresh }) });
      for (let attempt = 0; attempt < 600; attempt += 1) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const state = await api<{ status: string; error: string | null; stage?: string; result?: BuildResult }>(`v1/universe/jobs/${job.id}`);
        if (state.status === 'succeeded') { setNote(buildSummary(state.result)); break; }
        if (state.status === 'failed' || state.status === 'cancelled') throw new Error(state.error ?? 'universe build failed');
        setBusy(state.stage?.startsWith('universe: ') ? `Building · ${state.stage.slice(10)}…` : 'Building universe…');
      }
      setBusy('');
      if (missing || requested) await load(missing || requested); else void loadStats();
    } catch (failure) { setError(errorMessage(failure, 'Unable to build the universe.')); setBusy(''); }
  }

  const groups = useMemo(() => {
    const out = new Map<Section, RelationGroup[]>();
    for (const group of entity?.relations ?? []) {
      const key = sectionOf(group.type, group.family);
      out.set(key, [...(out.get(key) ?? []), group]);
    }
    return out;
  }, [entity]);
  const tabs = SECTION_LABELS.filter(([key]) => key === 'overview' || groups.has(key) || (key === 'supply' && ['company', 'private'].includes(entity?.node.type ?? '')));
  const node = entity?.node;
  const symbol = node ? symbolOf(node) : null;
  const selectedNode = graph?.nodes.find(item => item.id === selected);
  const buildSymbol = symbol ?? (/^[A-Za-z][A-Za-z0-9.\-]{0,9}$/.test((missing || query).replace(/^ticker:/, '')) ? (missing || query).replace(/^ticker:/, '').toUpperCase() : '');

  return <div className="data-layout universe-layout">
    <Panel className="data-config" title="Find anything" subtitle="A ticker, company, person, fund, manager, CIK, CUSIP, ISIN or LEI">
      <form className="form-body" role="search" onSubmit={(event: FormEvent) => { event.preventDefault(); if (query.trim()) open(suggestions[0]?.id ?? query.trim()); }}>
        <label>Search<input value={query} maxLength={120} required disabled={!!busy && busy !== 'Loading…'} placeholder="AAPL, Berkshire, 037833100…" aria-autocomplete="list"
          onChange={event => setQuery(event.target.value)} /></label>
        {suggestions.length > 0 && <ul className="universe-suggestions" role="listbox" aria-label="Matches">{suggestions.map(item => <li key={item.id} role="option" aria-selected={false}>
          <button type="button" onClick={() => open(item.id)}><strong>{item.label}</strong><span>{TYPE_LABELS[item.type] ?? item.type} · {item.id}</span></button></li>)}</ul>}
        <label>Graph depth<select aria-label="Graph depth" value={depth} onChange={event => setDepth(Number(event.target.value))}><option value={1}>Direct links</option><option value={2}>Two hops</option><option value={3}>Three hops</option></select></label>
        <fieldset className="check-list"><legend>Relationships</legend>
          {FILTERS.map(([key, label]) => <label key={key} className="check"><input type="checkbox" checked={filters.has(key)} onChange={event => {
            const next = new Set(filters); if (event.target.checked) next.add(key); else next.delete(key); setFilters(next);
          }} />{label}</label>)}
        </fieldset>
        <button className="primary" type="submit" disabled={!!busy || !query.trim() || !types.length}>{busy === 'Loading…' ? busy : 'Open'}<span aria-hidden="true">↗</span></button>
        {entity && <button type="button" className="text-button" disabled={!!busy} onClick={() => void load(entity.uid)}>Apply filters</button>}
      </form>
      <div className="form-body universe-build">
        <button type="button" className="text-button" disabled={!!busy} onClick={() => void build(buildSymbol)}>{busy.startsWith('Building') ? busy : buildSymbol ? `Build / refresh around ${buildSymbol}` : 'Build from watchlist'}</button>
        <label className="check"><input type="checkbox" checked={refresh} onChange={event => setRefresh(event.target.checked)} />Rebuild everything, including symbols already in the graph</label>
        {note && <p className="fineprint" role="status">{note}</p>}
        <p className="fineprint">From SEC EDGAR: every listed company; boards and executives (Forms 3/4/5, proxies, 8-K Item 5.02); customers, suppliers, competitors and subsidiaries (10-K); 13F managers and N-PORT fund holdings. Plus prices, news, events, options, books and strategies. Every link cites its filing.</p>
        {stats && <p className="fineprint">{stats.engine === 'neo4j' ? 'Neo4j' : 'Kùzu (embedded)'} · {compactNumber(Object.values(stats.nodes).reduce((a, b) => a + b, 0))} entities · {compactNumber(Object.values(stats.edges).reduce((a, b) => a + b, 0))} links · {compactNumber(stats.aliases)} identifiers</p>}
      </div>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Universe request failed">{error}</ErrorBanner>}
      {entity && node && graph ? <>
        <div className="results-heading entity-heading"><div>
          <span className="section-label">{TYPE_LABELS[node.type] ?? node.type} · <code>{entity.uid}</code></span>
          <h2>{node.label}</h2>
          <div className="news-tags wrap identifiers">{Object.entries(entity.identifiers).flatMap(([scheme, values]) => values.slice(0, 4).map(value =>
            <span key={`${scheme}${value}`} className="tag"><b>{IDENTIFIER_LABELS[scheme] ?? scheme}</b> {value}</span>))}</div>
        </div>
          <div className="news-tags wrap entity-links">{symbol && <>
            <Link className="tag" href={`/data/historical?symbol=${encodeURIComponent(symbol)}`}>Prices</Link>
            <Link className="tag" href={`/data/fundamentals?symbol=${encodeURIComponent(symbol)}`}>Fundamentals</Link>
            <Link className="tag" href={`/data/events?symbol=${encodeURIComponent(symbol)}`}>Events</Link>
            <Link className="tag" href={`/data/news?symbol=${encodeURIComponent(symbol)}`}>News</Link>
            <Link className="tag" href={`/data/options?symbol=${encodeURIComponent(symbol)}`}>Options</Link></>}
            {entity.identifiers.cik && <a className="tag" href={`https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${entity.identifiers.cik[0]}`} target="_blank" rel="noreferrer">SEC filings ↗</a>}
            {typeof node.props.website === 'string' && <a className="tag" href={node.props.website.startsWith('http') ? node.props.website : `https://${node.props.website}`} target="_blank" rel="noreferrer">Website ↗</a>}
            {typeof node.props.url === 'string' && <a className="tag" href={node.props.url} target="_blank" rel="noreferrer">Source ↗</a>}
          </div>
        </div>
        <Tiles entity={entity} />
        <Panel title="Relationship graph" subtitle={`${graph.nodes.length - 1} linked · scroll or pinch to zoom, drag to pan, drag a node to pin it, double-click to expand`}>
          <GraphView data={graph} selected={selected} onSelect={setSelected} onExpand={id => void expand(id)} hidden={hidden}
            onToggleGroup={group => setHidden(current => { const next = new Set(current); if (next.has(group)) next.delete(group); else next.add(group); return next; })} />
          {selectedNode && selectedNode.id !== entity.uid && <div className="graph-selection">
            <span><strong>{selectedNode.label}</strong> · {TYPE_LABELS[selectedNode.type] ?? selectedNode.type}</span>
            <button type="button" className="text-button" onClick={() => void expand(selectedNode.id)}>Expand links</button>
            <button type="button" className="primary" onClick={() => open(selectedNode.id)}>Open {selectedNode.label.length > 24 ? 'entity' : selectedNode.label}</button>
          </div>}
        </Panel>
        <Panel title="Everything linked" actions={<ButtonTabs label="Relationship sections" items={tabs} active={tabs.some(([key]) => key === section) ? section : 'overview'} onSelect={setSection} />}>
          {section === 'overview' ? <div className="two-column flat">
            <table className="graph-props"><tbody>{Object.entries(node.props).filter(([key]) => !HIDDEN_PROPS.has(key)).map(([key, value]) =>
              <tr key={key}><th>{key.replace(/_/g, ' ')}</th><td>{propValue(key, value)}</td></tr>)}</tbody></table>
            {node.props.fundamentals ? <table className="graph-props"><caption>Latest fiscal year</caption><tbody>{Object.entries(node.props.fundamentals as Record<string, unknown>).map(([key, value]) =>
              <tr key={key}><th>{key.replace(/_/g, ' ')}</th><td>{/eps/.test(key) ? String(value) : propValue(key === 'shares_outstanding' ? 'shares' : `${key}_value`, value)}</td></tr>)}</tbody></table>
              : <div>{entity.relations.slice(0, 3).map(group => <RelationTable key={`${group.type}${group.direction}`} group={group} onOpen={open} />)}</div>}
          </div> : section === 'leadership' ? <LeadershipSection groups={groups.get('leadership') ?? []} onOpen={open} />
            : section === 'supply' ? <SupplySection uid={entity.uid} groups={groups.get('supply') ?? []} onOpen={open} />
            : <div className="relation-columns">{(groups.get(section) ?? []).map(group => <RelationTable key={`${group.type}${group.direction}`} group={group} onOpen={open} />)}</div>}
        </Panel>
      </> : !error && <EmptyState title={missing ? `${missing} is not in the universe yet.` : 'One id for every company, person, fund and instrument.'}>
        {missing ? `Build around ${buildSymbol || 'it'} to pull its SEC profile, insiders, fund and 13F holders, prices, news and events.`
          : 'Search a ticker, company, director, fund or asset manager, or any CIK, CUSIP, ISIN or LEI. Everything QuanTerm knows about it is linked through its universe id.'}
      </EmptyState>}
    </div>
  </div>;
}
