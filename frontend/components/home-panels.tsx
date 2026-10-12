"use client";

import Link from 'next/link';
import { useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage, money, percent, tone } from '../lib/format';
import { useLiveTicks } from '../lib/market-socket';
import { livePosition, MARKET_KINDS, type Summary } from '../lib/portfolio';
import { strategyDocs } from '../lib/strategies';
import { Panel } from './ui/panel';

type Report = { id: string; symbol: string; strategy?: string; created_at: string; metrics?: { total_return?: number; sharpe?: number | null } };

/** Paper portfolio across all books: market-marked by the API, live-overlaid in the browser. */
export function PortfolioSnapshot() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try { setSummary(await api<Summary>('v1/portfolio/summary', { signal: controller.signal })); setError(''); }
      catch (error) { if (!controller.signal.aborted) setError(errorMessage(error, 'Unable to load portfolios.')); }
      if (!controller.signal.aborted) timer = setTimeout(load, 60_000);
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, []);
  const top = (summary?.positions ?? []).slice(0, 5);
  const ticks = useLiveTicks(useMemo(() => [...new Set(top.filter(p => MARKET_KINDS.includes(p.kind)).map(p => p.symbol))], [summary]));
  const rows = top.map(position => ({ position, value: livePosition(position, ticks.get(position.symbol)) }));
  const liveDelta = rows.reduce((sum, row) => sum + row.value.market_value - Number(row.position.market_value), 0);
  const totals = summary?.totals;
  return <Panel title="Portfolio" subtitle={summary ? `${summary.books.length} paper books · ${summary.positions.length} positions` : 'Loading paper books…'} actions={<Link className="text-link" href="/portfolio">Open portfolio →</Link>}>
    {totals && <div className="book-grid">
      <div><span>Equity</span><strong>{money(Number(totals.equity) + liveDelta)}</strong></div>
      <div><span>Day P&amp;L</span><strong className={tone(Number(totals.day_pnl))}>{money(totals.day_pnl)}</strong></div>
      <div><span>Unrealized</span><strong className={tone(Number(totals.unrealized_pnl) + liveDelta)}>{money(Number(totals.unrealized_pnl) + liveDelta)}</strong></div>
    </div>}
    {rows.length > 0 && <div className="table-scroll"><table><thead><tr><th>Position</th><th>Book</th><th>Value</th><th>Unrealized</th></tr></thead>
      <tbody>{rows.map(({ position, value }) => <tr key={`${position.book_id}:${position.id}`}><td>{position.symbol}{value.live ? <span className="live-pill">LIVE</span> : position.mark_source === 'market' ? <span className="live-pill muted">MKT</span> : null}</td><td className="text muted">{position.book}</td><td>{money(value.market_value)}</td><td className={tone(value.unrealized_pnl)}>{money(value.unrealized_pnl)}</td></tr>)}</tbody></table></div>}
    {summary && summary.exposure.length > 0 && <div className="exposure">{summary.exposure.map(row => <div key={row.asset_class} title={`${row.asset_class} ${(row.weight * 100).toFixed(1)}%`}><span>{row.asset_class}</span><i style={{ width: `${Math.max(row.weight * 100, 2)}%` }} /><b>{(row.weight * 100).toFixed(1)}%</b></div>)}</div>}
    {summary && !summary.books.length && <p className="empty-small">No paper books yet. <Link className="text-link" href="/portfolio">Create one →</Link></p>}
    {error && <p className="empty-small negative">{error}</p>}
  </Panel>;
}

export function RecentReports() {
  const [reports, setReports] = useState<Report[] | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api<{ reports: Report[] }>('v1/reports', { signal: controller.signal }).then(value => setReports(value.reports.slice(0, 6))).catch(() => { if (!controller.signal.aborted) setReports([]); });
    return () => controller.abort();
  }, []);
  const name = (id?: string) => strategyDocs.find(item => item.id === id)?.name ?? id ?? '—';
  return <Panel title="Recent research" actions={<Link className="text-link" href="/library">Library →</Link>}>
    {reports && reports.length > 0 ? <div className="table-scroll"><table><thead><tr><th>Symbol</th><th>Strategy</th><th>Return</th><th>Sharpe</th><th>Saved</th></tr></thead>
      <tbody>{reports.map(report => <tr key={report.id}><td>{report.symbol}</td><td className="text">{name(report.strategy)}</td><td className={tone(report.metrics?.total_return)}>{percent(report.metrics?.total_return)}</td><td>{report.metrics?.sharpe?.toFixed(2) ?? '—'}</td><td className="muted">{new Date(report.created_at).toLocaleDateString()}</td></tr>)}</tbody></table></div>
      : <p className="empty-small">{reports ? 'Completed backtests appear here.' : 'Loading…'}</p>}
  </Panel>;
}
