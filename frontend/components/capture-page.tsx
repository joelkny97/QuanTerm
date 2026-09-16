"use client";


import { FormEvent, useState } from 'react';
import { api } from '../lib/api';
import { WorkspaceHeader } from './workspace-header';

interface Capture { id: string; symbol: string; rows: Record<string, unknown>[]; note?: string; fetched_at: string }

export function CapturePage({ kind }: { kind: 'options' | 'stream' }) {
  const stream = kind === 'stream';
  const [symbol, setSymbol] = useState(stream ? 'AMZN,AAPL,MSFT' : 'AMZN');
  const [expiration, setExpiration] = useState('');
  const [count, setCount] = useState(10);
  const [result, setResult] = useState<Capture | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [format, setFormat] = useState('csv');
  async function capture(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(''); setResult(null);
    try { setResult(await api<Capture>(`v1/data/${kind}`, { method: 'POST', body: JSON.stringify(stream ? { source: 'yahoo_stream', symbols: symbol, count } : { source: 'yahoo_options', symbol, ...(expiration && { expiration }) }) })); }
    catch (error) { setError(error instanceof Error ? error.message : 'Capture failed.'); }
    finally { setBusy(false); }
  }
  const keys = result ? [...new Set(result.rows.flatMap(row => Object.keys(row)))] : [];
  return <><WorkspaceHeader /><main><div className="page-heading"><div><span className="eyebrow">DATA DESK</span><h1>{stream ? 'Live tick capture' : 'Options chains'}</h1><p>{stream ? 'Capture actual Yahoo websocket messages for research and export.' : 'Fetch calls and puts for a symbol and expiration.'}</p></div><span className="scope-tag">Yahoo Finance</span></div>
    <div className="data-layout"><section className="panel"><div className="panel-heading"><h2>{stream ? 'Stream subscription' : 'Chain request'}</h2></div><form className="form-body" onSubmit={capture}><label>{stream ? 'Symbols · comma separated' : 'Symbol'}<input value={symbol} required disabled={busy} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>{stream ? <label>Maximum messages<input type="number" min="1" max="100" value={count} disabled={busy} onChange={e => setCount(Number(e.target.value))} /></label> : <label>Expiration <span>optional</span><input type="date" value={expiration} disabled={busy} onChange={e => setExpiration(e.target.value)} /></label>}<p className="fineprint">{stream ? 'Capture ends after 10 seconds or the message limit. Closed markets may return no ticks. These are quotes, not exchange depth.' : 'An empty expiration requests the provider’s default chain. Access depends on Yahoo session availability.'}</p><button className="primary" disabled={busy}>{busy ? 'Fetching…' : stream ? 'Capture live ticks' : 'Fetch options'}</button></form></section>
    <div className="results-column">{error && <div className="error-banner" role="alert">{error}</div>}{result ? <><div className="results-heading"><div><h2>{result.symbol} · {result.rows.length} records</h2><p className="fineprint">Saved to the local database · {new Date(result.fetched_at).toLocaleString()}</p></div><div className="export-controls"><select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{['csv', 'json', 'jsonl', 'parquet', 'sqlite'].map(value => <option key={value}>{value}</option>)}</select><a className="secondary" href={`/api/v1/datasets/${result.id}/export/${format}`}>Download</a></div></div><section className="panel"><div className="table-scroll capture-table"><table><thead><tr>{keys.map(key => <th key={key}>{key.replaceAll('_', ' ')}</th>)}</tr></thead><tbody>{result.rows.slice(0, 100).map((row, i) => <tr key={i}>{keys.map(key => <td key={key}>{row[key] === null || row[key] === undefined ? '—' : typeof row[key] === 'object' ? JSON.stringify(row[key]) : String(row[key])}</td>)}</tr>)}</tbody></table>{!result.rows.length && <p className="empty-small">No messages arrived during the capture window.</p>}</div><p className="retention">Preview: first 100 records. Downloads contain every captured record.</p></section><p className="fineprint">{result.note || 'Options are saved for inspection. The current strategy engine backtests daily stock bars, not option contracts.'}</p></> : <section className="panel empty-results"><h3>{stream ? 'Listen to the market.' : 'Inspect the contract chain.'}</h3><p>Captured data is stored locally and can be exported.<br />Provider failures stay visible; sample data is never substituted.</p></section>}</div></div>
  </main></>;
}
