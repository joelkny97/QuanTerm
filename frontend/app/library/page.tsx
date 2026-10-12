"use client";

import { ChangeEvent, FormEvent, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { EquityChart } from '../../components/equity-chart';
import { EmptyState, ErrorBanner, KpiTile } from '../../components/ui/feedback';
import { Panel } from '../../components/ui/panel';
import { ButtonTabs } from '../../components/ui/tabs';
import { api } from '../../lib/api';
import { DATASET_KEY, EXPORT_FORMATS, type Dataset } from '../../lib/dataset';
import { parseMarketData } from '../../lib/data';
import { downloadJson } from '../../lib/download';
import { errorMessage, money, percent, tone } from '../../lib/format';
import type { Report } from '../../lib/types';

interface Saved { id: string; symbol: string; created_at: string; source?: string; kind?: string; row_count?: number; strategy?: string; name?: string; run_id?: string }
type Tab = 'reports' | 'datasets' | 'portfolios' | 'orderbooks';
const TABS = [['reports', 'Reports'], ['datasets', 'Datasets'], ['portfolios', 'Portfolios'], ['orderbooks', 'Order books']] as const;
interface Book { symbol: string; kind: string; note?: string; final?: {cash: number; equity: number; quantity: number}; fills?: Record<string, unknown>[]; snapshots?: Record<string, unknown>[] }

export default function LibraryPage() {
  const router = useRouter();
  const selection = useRef(0);
  const [importSymbol, setImportSymbol] = useState('AMZN');
  const [importTable, setImportTable] = useState('data');
  const [importing, setImporting] = useState(false);
  const [tab, setTab] = useState<Tab>('reports');
  const [datasets, setDatasets] = useState<Saved[]>([]);
  const [reports, setReports] = useState<Saved[]>([]);
  const [books, setBooks] = useState<{portfolios: Saved[]; orderbooks: Saved[]}>({portfolios: [], orderbooks: []});
  const [selected, setSelected] = useState<Saved | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [book, setBook] = useState<Book | null>(null);
  const [error, setError] = useState('');
  const [name, setName] = useState('');
  const [format, setFormat] = useState('csv');
  const [table, setTable] = useState('fills');
  async function refresh() {
    try {
      const [data, runs, savedBooks] = await Promise.all([api<{datasets: Saved[]}>('v1/datasets'), api<{reports: Saved[]}>('v1/reports'), api<typeof books>('v1/books')]);
      setDatasets(data.datasets); setReports(runs.reports); setBooks(savedBooks); setError('');
    } catch (error) { setError(errorMessage(error, 'Unable to load saved records.')); }
  }
  useEffect(() => { void refresh(); }, []);
  async function choose(item: Saved) {
    const requestId = ++selection.current;
    setSelected(item); setReport(null); setBook(null); setError('');
    try {
      if (tab === 'reports') { const value = await api<Report>(`v1/runs/${item.id}`); if (selection.current === requestId) setReport(value); }
      else if (tab !== 'datasets') { const value = await api<Book>(`v1/books/${tab}/${item.id}`); if (selection.current === requestId) setBook(value); }
    } catch (error) { setError(errorMessage(error, 'Unable to open record.')); }
  }
  async function useData() {
    if (!selected) return;
    try {
      const data = await api<Dataset>(`v1/datasets/${selected.id}`);
      if (!data.backtest_ready || data.interval !== '1d') throw new Error(data.validation_error || 'This dataset is not eligible for daily stock backtesting.');
      parseMarketData(JSON.stringify(data.rows));
      sessionStorage.setItem(DATASET_KEY, JSON.stringify({ rows: data.rows, symbol: data.symbol, name: `Saved ${data.symbol} · ${data.source}` }));
      router.push('/backtest');
    } catch (error) { setError(errorMessage(error, 'Unable to load dataset.')); }
  }
  async function savePortfolio(event: FormEvent) {
    event.preventDefault(); if (!selected) return;
    try { await api('v1/portfolios', {method: 'POST', body: JSON.stringify({run_id: selected.id, name})}); setName(''); await refresh(); }
    catch (error) { setError(errorMessage(error, 'Unable to name portfolio.')); }
  }
  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setImporting(true); setError('');
    try {
      if (file.size > 900000) throw new Error('Use a file smaller than 900 KB.');
      const body = new FormData(); body.append('file', file); body.append('symbol', importSymbol); body.append('table', importTable);
      const response = await fetch('/api/v1/data/import', {method: 'POST', body});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Import failed.');
      await refresh(); setTab('datasets'); setSelected(null); setReport(null); setBook(null);
    } catch (error) { setError(errorMessage(error, 'Unable to import dataset.')); }
    finally { setImporting(false); event.target.value = ''; }
  }
  const items = tab === 'datasets' ? datasets : tab === 'reports' ? reports : tab === 'portfolios' ? books.portfolios : books.orderbooks;
  const rows = book?.fills ?? book?.snapshots ?? [];
  const keys = rows.length ? Object.keys(rows[0]) : [];
  return <><div className="results-heading"><ButtonTabs label="Record type" items={TABS} active={tab} onSelect={key => {selection.current++; setTab(key); setSelected(null); setReport(null); setBook(null);}} /><button className="secondary" onClick={refresh}>Refresh library</button></div>{error && <ErrorBanner>{error}</ErrorBanner>}
    {tab === 'datasets' && <section className="panel import-panel" aria-label="Import dataset"><label>Fallback symbol<input aria-label="Import fallback symbol" value={importSymbol} onChange={e => setImportSymbol(e.target.value.toUpperCase())} /></label><label>SQLite table<input aria-label="SQLite import table" value={importTable} onChange={e => setImportTable(e.target.value)} /></label><label>{importing ? 'Importing…' : 'Import CSV / JSON / JSONL / Parquet / SQLite'}<input aria-label="Import saved dataset" type="file" accept=".csv,.json,.jsonl,.ndjson,.parquet,.pq,.sqlite,.sqlite3,.db" disabled={importing} onChange={importFile} /></label></section>}
    <div className="data-layout"><Panel title={`${items.length} saved records`}><ul className="run-list saved-list">{items.map(item => <li key={item.id}><button className={selected?.id === item.id ? 'selected' : ''} onClick={() => choose(item)}><div><strong>{item.name || item.symbol}</strong><span>{item.source || item.strategy || item.id.slice(0, 8)}</span><small>{new Date(item.created_at).toLocaleString()}</small></div></button></li>)}</ul>{!items.length && <p className="empty-small">Fetch data or finish a backtest to create saved records.</p>}</Panel>
    <div className="results-column">{selected ? <><div className="results-heading"><h2>{selected.name || selected.symbol}</h2>{report && <button className="secondary" onClick={() => downloadJson(`report-${selected.id}.json`, report)}>Full report JSON</button>}</div>
      {tab === 'datasets' && <section className="panel source-instructions"><h2>{selected.row_count} records · {selected.kind}</h2><p>{selected.source}</p><div className="export-controls"><select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{EXPORT_FORMATS.map(value => <option key={value}>{value}</option>)}</select><a className="secondary" href={`/api/v1/datasets/${selected.id}/export/${format}`}>Download data</a><button className="primary" onClick={useData}>Use in backtest</button></div></section>}
      {report && <><div className="metrics-grid"><KpiTile label="Total return" value={percent(report.metrics.total_return)} tone={tone(report.metrics.total_return)} /><KpiTile label="Sharpe" value={report.metrics.sharpe?.toFixed(2) ?? '—'} /><KpiTile label="Max drawdown" value={percent(report.metrics.max_drawdown)} /><KpiTile label="Final equity" value={money(report.snapshots.at(-1)!.equity)} /></div><EquityChart report={report} /><section className="panel source-instructions"><h2>Export report tables</h2><div className="export-controls"><select aria-label="Report table" value={table} onChange={e => setTable(e.target.value)}>{['fills', 'signals', 'snapshots', 'inputs'].map(value => <option key={value}>{value}</option>)}</select><select aria-label="Table format" value={format} onChange={e => setFormat(e.target.value)}>{EXPORT_FORMATS.map(value => <option key={value}>{value}</option>)}</select><a className="secondary" href={`/api/v1/runs/${selected.id}/tables/${table}/${format}`}>Download table</a></div><form className="portfolio-name" onSubmit={savePortfolio}><label>Save a named portfolio snapshot<input value={name} maxLength={80} required onChange={e => setName(e.target.value)} placeholder="AMZN trend research" /></label><button className="primary">Save portfolio</button></form></section></>}
      {book && <><section className="panel source-instructions"><h2>{book.kind === 'simulated_portfolio' ? 'Portfolio book' : 'Simulated execution book'}</h2><p>{book.note || 'Cash and holdings from a completed single-symbol simulation.'}</p>{book.final && <div className="book-grid"><div><span>Cash</span><strong>{money(book.final.cash)}</strong></div><div><span>Equity</span><strong>{money(book.final.equity)}</strong></div><div><span>Shares</span><strong>{book.final.quantity}</strong></div></div>}</section><section className="panel"><div className="table-scroll capture-table"><table><thead><tr>{keys.map(key => <th key={key}>{key.replaceAll('_', ' ')}</th>)}</tr></thead><tbody>{rows.slice(-100).map((row, i) => <tr key={i}>{keys.map(key => <td key={key}>{String(row[key] ?? '—')}</td>)}</tr>)}</tbody></table></div><p className="retention">Latest 100 records. Download the full tables from the report.</p></section></>}
    </> : <EmptyState title="Your research, retained.">Select a saved record to inspect its data, performance or book.</EmptyState>}</div></div>
  </>;
}
