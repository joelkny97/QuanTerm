"use client";

import { FormEvent, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { EXPORT_FORMATS } from '../lib/dataset';
import { errorMessage, money, percent } from '../lib/format';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';
import { SymbolField } from './symbol-field';

interface Capture { id: string; symbol: string; provider?: string; rows: Record<string, unknown>[]; note?: string; fetched_at: string; expiration?: string; expirations?: string[]; underlying?: number | null; iv30?: number | null }

interface OptionsMetrics { latest: Record<string, number | string | null>; history: Record<string, number | string | null>[]; note: string }
const num = (value: unknown) => typeof value === 'number' ? value : null;
const compactMoney = (value: unknown) => { const v = num(value); if (v === null) return '—'; const abs = Math.abs(v); return abs >= 1e9 ? `$${(v / 1e9).toFixed(2)}B` : abs >= 1e6 ? `$${(v / 1e6).toFixed(1)}M` : money(v); };

const cell = (value: unknown) => value === null || value === undefined ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value);

/** One-shot options chain capture, saved as a dataset. */
export function OptionsCapture() {
  const [symbol, setSymbol] = useState('AMZN');
  const [expiration, setExpiration] = useState('');
  const [source, setSource] = useState('cboe_options');
  const [result, setResult] = useState<Capture | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [format, setFormat] = useState('csv');
  const [metrics, setMetrics] = useState<OptionsMetrics | null>(null);
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
  }, []);
  async function load(chosen: string) {
    setBusy(true); setError('');
    try { setResult(await api<Capture>('v1/data/options', { method: 'POST', body: JSON.stringify({ source, symbol, ...(chosen && { expiration: chosen }) }) })); }
    catch (error) { setError(errorMessage(error, 'Capture failed.')); }
    finally { setBusy(false); }
  }
  async function capture(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(''); setResult(null); setMetrics(null);
    api<OptionsMetrics>(`v1/options/${encodeURIComponent(symbol)}/metrics`).then(setMetrics).catch(() => setMetrics(null));
    try { setResult(await api<Capture>('v1/data/options', { method: 'POST', body: JSON.stringify({ source, symbol, ...(expiration && { expiration }) }) })); }
    catch (error) { setError(errorMessage(error, 'Capture failed.')); }
    finally { setBusy(false); }
  }
  const keys = result ? [...new Set(result.rows.flatMap(row => Object.keys(row)))] : [];
  return <div className="data-layout">
    <Panel title="Chain request" subtitle="Calls and puts for a symbol and expiration">
      <form className="form-body" onSubmit={capture}>
        <SymbolField value={symbol} feed="options_chain" disabled={busy} onChange={setSymbol} />
        <label>Source<select aria-label="Options source" value={source} disabled={busy} onChange={e => setSource(e.target.value)}><option value="cboe_options">Cboe delayed (greeks)</option><option value="yahoo_options">Yahoo (falls back to Cboe)</option></select></label>
        <label>Expiration <span>optional</span><input type="date" value={expiration} disabled={busy} onChange={e => setExpiration(e.target.value)} /></label>
        <p className="fineprint">An empty expiration returns the nearest one. Cboe quotes are about 15 minutes delayed and include implied volatility and greeks.</p>
        <button className="primary" disabled={busy}>{busy ? 'Fetching…' : 'Fetch options'}</button>
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner>{error}</ErrorBanner>}
      {result ? <>
        <div className="results-heading"><div><h2>{result.symbol}{result.expiration ? ` · ${result.expiration}` : ''} · {result.rows.length} contracts</h2>{result.underlying ? <p className="fineprint">{result.provider} · underlying {result.underlying}{result.iv30 ? ` · 30-day IV ${result.iv30.toFixed(1)}%` : ''}</p> : null}<p className="fineprint">Saved to the local database · {new Date(result.fetched_at).toLocaleString()}</p></div><div className="export-controls"><select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{EXPORT_FORMATS.map(value => <option key={value}>{value}</option>)}</select><a className="secondary" href={`/api/v1/datasets/${result.id}/export/${format}`}>Download</a></div></div>
        {metrics && <>
          <div className="metrics-grid">
            <KpiTile label="ATM IV · 30 days" value={percent(num(metrics.latest.atm_iv_30), 1)} detail={`90 days ${percent(num(metrics.latest.atm_iv_90), 1)} · slope ${percent(num(metrics.latest.term_slope), 1)}`} />
            <KpiTile label="25Δ skew" value={percent(num(metrics.latest.skew_25d), 1)} detail="Put IV − call IV" />
            <KpiTile label="Put / call" value={num(metrics.latest.put_call_volume)?.toFixed(2) ?? '—'} detail={`Open interest ${num(metrics.latest.put_call_oi)?.toFixed(2) ?? '—'}`} />
            <KpiTile label="IV − realized" value={percent(num(metrics.latest.iv_rv_spread), 1)} detail={`Realized 20d ${percent(num(metrics.latest.realized_vol_20), 1)} · GEX ${compactMoney(metrics.latest.gamma_exposure)}/1%`} />
          </div>
          <Panel title="Options metrics history" subtitle={metrics.note}>
            <div className="table-scroll"><table><thead><tr><th>Session</th><th>ATM IV 30</th><th>Skew</th><th>Put/call</th><th>IV − RV</th><th>Gamma $/1%</th></tr></thead>
              <tbody>{metrics.history.slice(-15).reverse().map(row => <tr key={String(row.session)}><td>{String(row.session)}</td><td>{percent(num(row.atm_iv_30), 1)}</td><td>{percent(num(row.skew_25d), 1)}</td>
                <td>{num(row.put_call_volume)?.toFixed(2) ?? '—'}</td><td>{percent(num(row.iv_rv_spread), 1)}</td><td>{compactMoney(row.gamma_exposure)}</td></tr>)}</tbody></table></div>
          </Panel>
        </>}
        {result.expirations && result.expirations.length > 1 && <div className="tabs" role="group" aria-label="Expirations">{result.expirations.filter(day => day >= new Date().toISOString().slice(0, 10)).slice(0, 12).map(day =>
          <button key={day} type="button" aria-pressed={day === result.expiration} disabled={busy} onClick={() => { setExpiration(day); void load(day); }}>{day}</button>)}</div>}
        <section className="panel"><div className="table-scroll capture-table"><table><thead><tr>{keys.map(key => <th key={key}>{key.replaceAll('_', ' ')}</th>)}</tr></thead><tbody>{result.rows.slice(0, 100).map((row, i) => <tr key={i}>{keys.map(key => <td key={key}>{cell(row[key])}</td>)}</tr>)}</tbody></table>{!result.rows.length && <p className="empty-small">The provider returned no contracts.</p>}</div><p className="retention">Preview: first 100 records. Downloads contain every captured record.</p></section>
        <p className="fineprint">{result.note || 'Options are saved for inspection. The current strategy engine backtests daily stock bars, not option contracts.'}</p>
      </> : <EmptyState title="Inspect the contract chain.">Captured data is stored locally and can be exported. Provider failures stay visible; sample data is never substituted.</EmptyState>}
    </div>
  </div>;
}
