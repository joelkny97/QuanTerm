"use client";

import { FormEvent, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { compact, EVENT_GROUPS, TIMING, type CompanyEvent, type EventsResult, type Study } from '../lib/company';
import { errorMessage, percent } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { HighchartsChart } from './highcharts-chart';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';

function detail(event: CompanyEvent): string {
  if (event.type === 'earnings') {
    const parts = [];
    if (event.eps_reported !== undefined) parts.push(`EPS ${event.eps_reported.toFixed(2)}${event.eps_derived ? '*' : ''}`);
    if (event.eps_estimate != null) parts.push(`est. ${event.eps_estimate.toFixed(2)}`);
    if (event.surprise_pct != null) parts.push(`${event.surprise_pct >= 0 ? '+' : ''}${event.surprise_pct.toFixed(1)}% surprise`);
    if (event.revenue_reported) parts.push(`revenue ${compact(event.revenue_reported)}`);
    return parts.join(' · ');
  }
  if (event.dividend !== undefined) return `${event.dividend.toFixed(4)} per share`;
  if (event.split_ratio !== undefined) return `${event.split_ratio}:1`;
  return event.form ?? '';
}

const yearsAgo = (years: number) => { const day = new Date(); day.setFullYear(day.getFullYear() - years); return day.toISOString().slice(0, 10); };

export function EventsPage() {
  const [symbol, setSymbol] = useState('AAPL');
  const [group, setGroup] = useState('all');
  const [start, setStart] = useState(yearsAgo(3));
  const [end, setEnd] = useState(new Date().toISOString().slice(0, 10));
  const [result, setResult] = useState<EventsResult | null>(null);
  const [study, setStudy] = useState<Study | null>(null);
  const [benchmark, setBenchmark] = useState('SPY');
  const [busy, setBusy] = useState(false);
  const [studying, setStudying] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
  }, []);

  async function load(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(''); setStudy(null);
    const types = EVENT_GROUPS.find(item => item.id === group)?.types;
    try {
      setResult(await api<EventsResult>(`v1/events/${encodeURIComponent(symbol)}?start=${start}&end=${end}${types ? `&types=${types.join(',')}` : ''}`));
    } catch (failure) { setResult(null); setError(errorMessage(failure, 'Unable to load events.')); }
    finally { setBusy(false); }
  }

  async function runStudy() {
    if (!result) return;
    setStudying(true); setError('');
    try {
      const response = await api<{ all: Study }>('v1/events/study', { method: 'POST', body: JSON.stringify({ symbol: result.symbol, type: 'earnings', start: yearsAgo(10), end, window: [-5, 20], ...(benchmark ? { benchmark } : {}) }) });
      setStudy(response.all);
    } catch (failure) { setError(errorMessage(failure, 'Unable to run the event study.')); }
    finally { setStudying(false); }
  }

  const earnings = result?.events.filter(item => item.type === 'earnings').length ?? 0;
  return <div className="data-layout">
    <Panel className="data-config" title="Corporate events" subtitle="Earnings releases, 8-K events, filings, dividends and splits">
      <form className="form-body" onSubmit={load}>
        <label>Symbol<input value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} required disabled={busy} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>
        <label>Show<select value={group} disabled={busy} onChange={e => setGroup(e.target.value)}>{EVENT_GROUPS.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
        <div className="field-pair"><label>From<input type="date" required value={start} disabled={busy} onChange={e => setStart(e.target.value)} /></label><label>To<input type="date" required min={start} value={end} disabled={busy} onChange={e => setEnd(e.target.value)} /></label></div>
        <p className="fineprint">Times are SEC acceptance times. The reaction session is the first close that could reflect the event: after-close news moves the next session.</p>
        <button className="primary" type="submit" disabled={busy}>{busy ? 'Loading…' : 'Load events'}<span aria-hidden="true">↗</span></button>
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Events request failed">{error}</ErrorBanner>}
      {result ? <>
        <div className="results-heading"><div><span className="section-label">{result.profile.sicDescription ?? 'SEC filer'}{result.upcoming ? ` · next earnings ${result.upcoming.date}` : ''}</span><h2>{result.symbol} · {result.name} · {result.count} events</h2></div></div>
        {earnings > 0 && <Panel title="Earnings reaction study" subtitle="Average cumulative return around earnings releases, last 10 years" actions={<div className="export-controls"><select aria-label="Benchmark" value={benchmark} onChange={e => setBenchmark(e.target.value)}><option value="SPY">vs SPY (abnormal)</option><option value="">Raw returns</option></select><button className="secondary" disabled={studying} onClick={() => void runStudy()}>{studying ? 'Running…' : 'Run study'}</button></div>}>
          {study && study.count > 0 && study.mean_car ? <>
            <div className="metrics-grid">
              <KpiTile label="Releases" value={String(study.count)} detail={study.abnormal ? 'Returns net of benchmark' : 'Raw returns'} />
              <KpiTile label="Reaction day" value={percent(study.day0_mean)} detail={`Typical size ±${percent(study.day0_abs_mean)}`} />
              <KpiTile label="Drift after" value={percent(study.post_drift)} detail="Offset 0 → +20 sessions" />
              <KpiTile label="Positive by +20" value={percent(study.positive_share, 0)} detail={study.day0_t != null ? `Day-0 t-stat ${study.day0_t.toFixed(2)}` : 'Too few events for a t-stat'} />
            </div>
            <HighchartsChart title={`${result.symbol} cumulative return around earnings`} labels={study.offsets.map(String)} unit="return"
              series={[{ label: 'Mean', values: study.mean_car, color: 'series1' }, { label: 'Median', values: study.median_car ?? [], color: 'series2', dashed: true }]} />
          </> : <p className="empty-small">{study ? 'Not enough price history around these releases.' : 'Measure how the stock has moved around its earnings releases.'}</p>}
        </Panel>}
        <Panel title="Event timeline" subtitle={`${result.events.length ? `${result.events.at(-1)!.session} → ${result.events[0].session}` : 'No events in range'}`}>
          <div className="table-scroll"><table><thead><tr><th>Reaction session</th><th>Timing</th><th>Event</th><th>Details</th><th>Filing</th></tr></thead>
            <tbody>{result.events.map(item => <tr key={`${item.timestamp}-${item.type}-${item.label}`}>
              <td>{item.session}</td><td>{TIMING[item.timing]}</td><td><span className="subtle-badge">{item.type.replace(/_/g, ' ')}</span> {item.label}</td><td>{detail(item)}</td>
              <td>{item.url ? <a className="text-link" href={item.url} target="_blank" rel="noreferrer">{item.form ?? 'View'} ↗</a> : item.source === 'prices' ? 'Price feed' : '—'}</td>
            </tr>)}</tbody></table>{!result.events.length && <p className="empty-small">No events of this kind in the selected range.</p>}</div>
        </Panel>
        <details className="panel assumptions"><summary>Sources &amp; timing</summary><ul>{result.notes.map(note => <li key={note}>{note}</li>)}<li>* EPS for fiscal Q4 is derived from annual minus nine-month figures.</li></ul></details>
      </> : !error && <EmptyState title="Every event, with the session it moved.">Earnings releases with reported EPS, executive changes, M&amp;A, restatements, filings, dividends and splits, timestamped to the second.</EmptyState>}
    </div>
  </div>;
}
