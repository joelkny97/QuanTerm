"use client";

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage, money, percent, tone } from '../lib/format';
import { strategyDocs } from '../lib/strategies';
import { Panel } from './ui/panel';

type BookSummary = { id: string; name: string; updated_at: string };
type Book = { id: string; name: string; cash: string; equity: string; unrealized_pnl: string; realized_pnl: string; instruments: { quantity: string }[] };
type Report = { id: string; symbol: string; strategy?: string; created_at: string; metrics?: { total_return?: number; sharpe?: number | null } };

const MAX_BOOKS = 4;

/** Most recently updated paper books. Marks are manual until live marking lands. */
export function PortfolioSnapshot() {
  const [books, setBooks] = useState<Book[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      try {
        const list = await api<{ books: BookSummary[] }>('v1/portfolio-books', { signal: controller.signal });
        const recent = list.books.slice(0, MAX_BOOKS);
        const details = await Promise.all(recent.map(book => api<Book>(`v1/portfolio-books/${book.id}`, { signal: controller.signal })));
        if (!controller.signal.aborted) { setBooks(details); setTotal(list.books.length); }
      } catch (error) { if (!controller.signal.aborted) setError(errorMessage(error, 'Unable to load portfolios.')); }
    })();
    return () => controller.abort();
  }, []);
  const equity = books?.reduce((sum, book) => sum + Number(book.equity), 0) ?? 0;
  const unrealized = books?.reduce((sum, book) => sum + Number(book.unrealized_pnl), 0) ?? 0;
  return <Panel title="Portfolio" subtitle={books ? `${books.length} of ${total} paper books · manual marks` : 'Loading paper books…'} actions={<Link className="text-link" href="/portfolio">Open portfolio →</Link>}>
    {books && books.length > 0 && <div className="book-grid"><div><span>Marked equity</span><strong>{money(equity)}</strong></div><div><span>Unrealized P&amp;L</span><strong className={tone(unrealized)}>{money(unrealized)}</strong></div></div>}
    {books && books.length > 0 && <div className="table-scroll"><table><thead><tr><th>Book</th><th>Positions</th><th>Cash</th><th>Equity</th><th>Unrealized</th></tr></thead>
      <tbody>{books.map(book => <tr key={book.id} className="book-row"><td>{book.name}</td><td>{book.instruments.filter(item => Number(item.quantity) !== 0).length}</td><td>{money(book.cash)}</td><td>{money(book.equity)}</td><td className={tone(Number(book.unrealized_pnl))}>{money(book.unrealized_pnl)}</td></tr>)}</tbody></table></div>}
    {books && !books.length && <p className="empty-small">No paper books yet. <Link className="text-link" href="/portfolio">Create one →</Link></p>}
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
