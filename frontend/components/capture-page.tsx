"use client";

import { FormEvent, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { EXPORT_FORMATS } from '../lib/dataset';
import { errorMessage } from '../lib/format';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

interface Capture { id: string; symbol: string; rows: Record<string, unknown>[]; note?: string; fetched_at: string }

const cell = (value: unknown) => value === null || value === undefined ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value);

/** One-shot options chain capture, saved as a dataset. */
export function OptionsCapture() {
  const [symbol, setSymbol] = useState('AMZN');
  const [expiration, setExpiration] = useState('');
  const [result, setResult] = useState<Capture | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [format, setFormat] = useState('csv');
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
  }, []);
  async function capture(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(''); setResult(null);
    try { setResult(await api<Capture>('v1/data/options', { method: 'POST', body: JSON.stringify({ source: 'yahoo_options', symbol, ...(expiration && { expiration }) }) })); }
    catch (error) { setError(errorMessage(error, 'Capture failed.')); }
    finally { setBusy(false); }
  }
  const keys = result ? [...new Set(result.rows.flatMap(row => Object.keys(row)))] : [];
  return <div className="data-layout">
    <Panel title="Chain request" subtitle="Calls and puts for a symbol and expiration">
      <form className="form-body" onSubmit={capture}>
        <label>Symbol<input value={symbol} required disabled={busy} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>
        <label>Expiration <span>optional</span><input type="date" value={expiration} disabled={busy} onChange={e => setExpiration(e.target.value)} /></label>
        <p className="fineprint">An empty expiration requests the provider’s default chain. Access depends on Yahoo session availability.</p>
        <button className="primary" disabled={busy}>{busy ? 'Fetching…' : 'Fetch options'}</button>
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner>{error}</ErrorBanner>}
      {result ? <>
        <div className="results-heading"><div><h2>{result.symbol} · {result.rows.length} records</h2><p className="fineprint">Saved to the local database · {new Date(result.fetched_at).toLocaleString()}</p></div><div className="export-controls"><select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{EXPORT_FORMATS.map(value => <option key={value}>{value}</option>)}</select><a className="secondary" href={`/api/v1/datasets/${result.id}/export/${format}`}>Download</a></div></div>
        <section className="panel"><div className="table-scroll capture-table"><table><thead><tr>{keys.map(key => <th key={key}>{key.replaceAll('_', ' ')}</th>)}</tr></thead><tbody>{result.rows.slice(0, 100).map((row, i) => <tr key={i}>{keys.map(key => <td key={key}>{cell(row[key])}</td>)}</tr>)}</tbody></table>{!result.rows.length && <p className="empty-small">The provider returned no contracts.</p>}</div><p className="retention">Preview: first 100 records. Downloads contain every captured record.</p></section>
        <p className="fineprint">{result.note || 'Options are saved for inspection. The current strategy engine backtests daily stock bars, not option contracts.'}</p>
      </> : <EmptyState title="Inspect the contract chain.">Captured data is stored locally and can be exported. Provider failures stay visible; sample data is never substituted.</EmptyState>}
    </div>
  </div>;
}
