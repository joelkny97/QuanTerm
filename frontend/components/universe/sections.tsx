"use client";

import { useEffect, useMemo, useRef, useState } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/modules/sankey.src.js';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { api } from '../../lib/api';
import { useChartColors } from '../../lib/chart-theme';
import { errorMessage } from '../../lib/format';
import {
  compactMoney, compactNumber, relationDetail, relationTitle, supplyFlows, TYPE_LABELS,
  type Evidence, type RelationGroup, type RelationItem, type SupplyChain,
} from '../../lib/universe';

/** "source" button: the filings, excerpt and confidence behind one relationship. */
export function SourceButton({ rid }: { rid: string }) {
  const [open, setOpen] = useState(false);
  const [found, setFound] = useState<Evidence | null>(null);
  const [error, setError] = useState('');
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open || found) return;
    api<Evidence>(`v1/universe/relationship/${rid}`).then(setFound).catch(failure => setError(errorMessage(failure, 'Source unavailable.')));
  }, [open, found, rid]);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);
  return <span className="evidence" ref={box}>
    <button type="button" className="text-button" aria-expanded={open} onClick={() => setOpen(!open)}>source</button>
    {open && <span className="evidence-popover" role="dialog" aria-label="Relationship source">
      {error ? <span>{error}</span> : !found ? <span>Loading…</span> : <>
        <span className="evidence-head"><b>{found.source_node?.label}</b> → <b>{found.target_node?.label}</b></span>
        <span className="subtle">{relationTitle(found.type, 'out')} · {String(found.props.confidence ?? 'unrated')} confidence{found.props.as_of ? ` · as of ${found.props.as_of}` : ''}</span>
        {typeof found.props.excerpt === 'string' && <q>{found.props.excerpt}</q>}
        {found.documents.length ? <ul>{found.documents.map(doc => <li key={doc.id}>
          {typeof doc.props.url === 'string' ? <a href={doc.props.url} target="_blank" rel="noreferrer">{doc.label} ↗</a> : doc.label}
          <span className="subtle"> {String(doc.props.form ?? '')} · filed {String(doc.props.filed ?? '—')}</span></li>)}</ul>
          : <span className="subtle">Computed by QuanTerm ({found.step}); no filing behind it.</span>}
      </>}
    </span>}
  </span>;
}

function Confidence({ value }: { value: unknown }) {
  return value ? <span className={`confidence ${String(value)}`} title={`${value} confidence`}>{String(value)}</span> : null;
}

export function RelationTable({ group, onOpen }: { group: RelationGroup; onOpen: (id: string) => void }) {
  return <div className="relation-group">
    <h4>{relationTitle(group.type, group.direction, group.title)} <span className="subtle-badge">{group.count}</span></h4>
    <ul className="relation-list">{group.items.map(item => <li key={item.rid ?? `${item.node.id}-${group.type}`}>
      <button type="button" className="text-link" onClick={() => onOpen(item.node.id)}>{item.node.label}</button>
      <span className="relation-meta"><span className="subtle-badge">{TYPE_LABELS[item.node.type] ?? item.node.type}</span>
        <Confidence value={item.props.confidence} />{item.rid && <SourceButton rid={item.rid} />}</span>
      <span className="relation-detail">{relationDetail(group.type, item.weight, item.props)}</span>
    </li>)}</ul>
    {group.count > group.items.length && <p className="fineprint">Showing the {group.items.length} strongest of {group.count}.</p>}
  </div>;
}

const year = (value: unknown) => typeof value === 'string' ? (value.endsWith('-01-01') ? value.slice(0, 4) : value) : '—';
const ROLE_ORDER: Record<string, number> = { chair: 0, lead_independent: 1, director: 2 };

/** Board of directors and executives (for a company), or the seats and offices a person holds. */
export function LeadershipSection({ groups, onOpen }: { groups: RelationGroup[]; onOpen: (id: string) => void }) {
  const find = (type: string, direction: 'in' | 'out') => groups.find(group => group.type === type && group.direction === direction)?.items ?? [];
  const board = [...find('BOARD_MEMBER_OF', 'in')].sort((a, b) => (ROLE_ORDER[String(a.props.role)] ?? 3) - (ROLE_ORDER[String(b.props.role)] ?? 3) || String(a.props.since ?? '9').localeCompare(String(b.props.since ?? '9')));
  const executives = [...find('EXECUTIVE_OF', 'in')].sort((a, b) => Number(Boolean(b.props.is_ceo)) - Number(Boolean(a.props.is_ceo)) || Number(b.props.total_comp ?? 0) - Number(a.props.total_comp ?? 0));
  const name = (item: RelationItem) => <button type="button" className="text-link" onClick={() => onOpen(item.node.id)}>{item.node.label}</button>;
  const others = groups.filter(group => !(['BOARD_MEMBER_OF', 'EXECUTIVE_OF'].includes(group.type) && group.direction === 'in'));
  return <div className="leadership">
    {board.length > 0 && <div className="relation-group"><h4>Board of directors <span className="subtle-badge">{board.length}</span></h4>
      <div className="table-scroll"><table className="leadership-table"><thead><tr><th>Name</th><th>Role</th><th>Independent</th><th>Committees</th><th>Since</th><th>Shares</th><th /></tr></thead>
        <tbody>{board.map(item => <tr key={item.rid} className={item.props.until ? 'former' : ''}>
          <td>{name(item)}</td><td>{({ chair: 'Chair', lead_independent: 'Lead independent', director: 'Director' } as Record<string, string>)[String(item.props.role)] ?? 'Director'}
            {item.props.title && item.props.role !== 'director' ? <small>{String(item.props.title)}</small> : null}</td>
          <td>{item.props.independent === true ? 'Yes' : item.props.independent === false ? 'No' : '—'}</td>
          <td>{Array.isArray(item.props.committees) ? (item.props.committees as string[]).map(c => c.replace(/ Committee$/, '')).join(', ') : '—'}</td>
          <td>{year(item.props.since)}{item.props.until ? ` – ${year(item.props.until)}` : ''}</td><td>{compactNumber(item.props.owned_shares)}</td><td><SourceButton rid={item.rid} /></td>
        </tr>)}</tbody></table></div></div>}
    {executives.length > 0 && <div className="relation-group"><h4>Executives <span className="subtle-badge">{executives.length}</span></h4>
      <div className="table-scroll"><table className="leadership-table"><thead><tr><th>Name</th><th>Title</th><th>Since</th><th>Pay</th><th>Shares</th><th>Sold / bought 12m</th><th /></tr></thead>
        <tbody>{executives.map(item => <tr key={item.rid} className={item.props.until ? 'former' : ''}>
          <td>{name(item)}{item.props.is_ceo ? <span className="subtle-badge">CEO</span> : null}</td><td>{String(item.props.title ?? '—')}</td>
          <td>{year(item.props.since)}{item.props.until ? ` – ${year(item.props.until)}` : ''}</td>
          <td>{item.props.total_comp ? `${compactMoney(item.props.total_comp)} (${item.props.comp_year ?? ''})` : '—'}</td><td>{compactNumber(item.props.owned_shares)}</td>
          <td>{item.props.sold_value_12m || item.props.bought_value_12m ? `${compactMoney(item.props.sold_value_12m ?? 0)} / ${compactMoney(item.props.bought_value_12m ?? 0)}` : '—'}</td>
          <td><SourceButton rid={item.rid} /></td>
        </tr>)}</tbody></table></div></div>}
    <div className="relation-columns flush">{others.map(group => <RelationTable key={`${group.type}${group.direction}`} group={group} onOpen={onOpen} />)}</div>
  </div>;
}

function SupplySankey({ chain }: { chain: SupplyChain }) {
  const colors = useChartColors();
  const flows = useMemo(() => supplyFlows(chain), [chain]);
  const options = useMemo<ChartOptions>(() => ({
    chart: { backgroundColor: 'transparent', animation: false, height: Math.max(260, Math.min(640, flows.nodes.length * 34)), style: { fontFamily: colors.font } },
    title: { text: undefined },
    accessibility: { description: `Supply chain around ${chain.nodes.find(node => node.id === chain.center)?.label ?? chain.center}` },
    tooltip: {
      backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink },
      formatter() {
        const point = this as unknown as { from?: string; to?: string; name?: string; options?: { share?: string; confidence?: string } };
        if (!point.from) return `<b>${point.name}</b>`;
        const label = (id?: string) => flows.nodes.find(node => node.id === id)?.name ?? id;
        return `${label(point.from)} → ${label(point.to)}<br/>${point.options?.share ?? ''}${point.options?.confidence ? ` · ${point.options.confidence} confidence` : ''}`;
      },
    },
    series: [{
      type: 'sankey', name: 'Supply chain', keys: ['from', 'to', 'weight'], nodePadding: 10, minLinkWidth: 2,
      nodes: flows.nodes.map(node => ({ id: node.id, name: node.name.length > 30 ? `${node.name.slice(0, 28)}…` : node.name, column: node.column,
        color: node.tier === 0 ? colors.series1 : node.tier < 0 ? colors.series3 : colors.up })),
      data: flows.links.map(link => ({ from: link.from, to: link.to, weight: link.weight, share: link.share, confidence: link.confidence,
        color: link.confidence === 'high' ? `${colors.series1}88` : `${colors.muted}55` })),
      dataLabels: { style: { color: colors.ink, textOutline: 'none', fontWeight: 'normal', fontSize: '11px' } },
    }],
  }) as ChartOptions, [flows, chain, colors]);
  return <div className="research-chart" role="figure" aria-label="Supply chain flows"><Chart options={options} containerProps={{ className: 'research-chart-container' }} /></div>;
}

/** Suppliers (upstream tiers) → company → customers (downstream tiers), with the lists, competitors and partners below. */
export function SupplySection({ uid, groups, onOpen }: { uid: string; groups: RelationGroup[]; onOpen: (id: string) => void }) {
  const [depth, setDepth] = useState(2);
  const [chain, setChain] = useState<SupplyChain | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    setError('');
    api<SupplyChain>(`v1/universe/supply-chain/${encodeURIComponent(uid)}?depth=${depth}`).then(setChain).catch(failure => { setChain(null); setError(errorMessage(failure, 'Supply chain unavailable.')); });
  }, [uid, depth]);
  const upstream = chain?.nodes.filter(node => (node.tier ?? 0) < 0).length ?? 0;
  const downstream = chain?.nodes.filter(node => (node.tier ?? 0) > 0).length ?? 0;
  return <div className="supply">
    <div className="supply-head">
      <span className="subtle">{upstream} upstream · {downstream} downstream · thicker links carry a disclosed share of revenue or receivables; dimmer links are read from 10-K text</span>
      <label>Tiers<select aria-label="Supply chain tiers" value={depth} onChange={event => setDepth(Number(event.target.value))}>
        <option value={1}>1</option><option value={2}>2</option><option value={3}>3</option></select></label>
    </div>
    {error && <p className="empty-small">{error}</p>}
    {chain && chain.edges.length > 0 ? <SupplySankey chain={chain} /> : chain && <p className="empty-small">No suppliers or customers disclosed yet. Build the company and its counterparties to fill the chain.</p>}
    <div className="relation-columns flush">{groups.map(group => <RelationTable key={`${group.type}${group.direction}`} group={group} onOpen={onOpen} />)}</div>
  </div>;
}
