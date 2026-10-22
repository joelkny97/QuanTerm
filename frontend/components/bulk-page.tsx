"use client";

import { FormEvent, useCallback, useEffect, useState } from 'react';
import { api, pause } from '../lib/api';
import { FEED_HINTS, jobDone, jobSummary, parseSymbols, type Basket, type BulkJob, type Feed, type FeedKey } from '../lib/bulk';
import { errorMessage } from '../lib/format';
import { SymbolPicker } from './symbol-picker';
import { ErrorBanner } from './ui/feedback';
import { JobProgress } from './ui/job-progress';
import { Panel } from './ui/panel';

const isoDay = (offset: number) => new Date(Date.now() - offset * 86_400_000).toISOString().slice(0, 10);
const PARAM_LABELS: Record<string, string> = { start: 'Start date', end: 'End date', period: 'Period', limit: 'Periods per symbol', days: 'Days back', expirations: 'Expirations' };
const OPTION_LABELS: Record<string, string> = { Q: 'Quarterly', FY: 'Annual', nearest: 'Nearest only', all: 'All listed' };
const DEFAULTS: Record<string, string> = { start: isoDay(365), end: isoDay(0), period: 'Q', limit: '8', days: '30', expirations: 'nearest' };
const download = (job: BulkJob, format: 'csv' | 'zip') => `/api/v1/data/bulk/${job.id}/download?format=${format}`;

/** One feed for many symbols: pick symbols or a list, run it in the background and download one CSV or a ZIP of per-symbol files. */
export function BulkPage() {
  const [feeds, setFeeds] = useState<Feed[]>([]);
  const [feed, setFeed] = useState<FeedKey>('history');
  const [params, setParams] = useState<Record<string, string>>(DEFAULTS);
  const [symbols, setSymbols] = useState<string[]>([]);
  const [basket, setBasket] = useState<Basket | null>(null);
  const [job, setJob] = useState<BulkJob | null>(null);
  const [jobs, setJobs] = useState<BulkJob[]>([]);
  const [error, setError] = useState('');

  const spec = feeds.find(item => item.key === feed);
  const running = !!job && !jobDone(job);
  const loadJobs = useCallback(() => api<{ jobs: BulkJob[] }>('v1/data/bulk').then(found => setJobs(found.jobs)).catch(() => undefined), []);

  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const requested = query.get('feed');
    const carried = parseSymbols(query.get('symbols') ?? '').symbols;
    if (carried.length) setSymbols(carried);
    api<{ feeds: Feed[] }>('v1/data/bulk/feeds').then(found => {
      setFeeds(found.feeds);
      if (requested && found.feeds.some(item => item.key === requested)) setFeed(requested as FeedKey);
    }).catch(failure => setError(errorMessage(failure, 'The data service is unavailable.')));
    void loadJobs();
  }, [loadJobs]);

  useEffect(() => {
    if (!job || jobDone(job)) return;
    const controller = new AbortController();
    (async () => {
      let current = job;
      while (!jobDone(current)) {
        await pause(1500, controller.signal);
        current = await api<BulkJob>(`v1/data/bulk/${current.id}`);
        setJob(current);
      }
      void loadJobs();
    })().catch(failure => { if ((failure as Error).name !== 'AbortError') setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [job?.id, loadJobs]); // eslint-disable-line react-hooks/exhaustive-deps

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!spec) return;
    setError('');
    try {
      const chosen = Object.fromEntries(Object.keys(spec.params).map(name => [name, params[name]]).filter(([, value]) => value));
      setJob(await api<BulkJob>('v1/data/bulk', { method: 'POST', body: JSON.stringify({ feed, symbols, params: chosen, basket: basket?.key ?? null }) }));
    } catch (failure) { setError(errorMessage(failure, 'Unable to start the download.')); }
  }

  const limit = spec?.max_symbols ?? 600;
  const failures = Object.entries(job?.results ?? {}).filter(([, result]) => !result.ok);
  return <div className="data-layout bulk-layout">
    <Panel className="data-config" title="Bulk download" subtitle="One data feed for many symbols at once">
      <form className="form-body" onSubmit={submit}>
        <label>Data feed<select value={feed} disabled={running} onChange={event => setFeed(event.target.value as FeedKey)}>
          {(feeds.length ? feeds : [{ key: 'history', label: 'Daily prices (OHLCV)' } as Feed]).map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select></label>
        <p className="fineprint">{FEED_HINTS[feed]}</p>
        {spec && Object.entries(spec.params).map(([name, kind]) => <label key={name}>{PARAM_LABELS[name] ?? name}
          {Array.isArray(kind)
            ? <select aria-label={PARAM_LABELS[name] ?? name} value={params[name]} disabled={running} onChange={event => setParams({ ...params, [name]: event.target.value })}>{kind.map(option => <option key={option} value={option}>{OPTION_LABELS[option] ?? option}</option>)}</select>
            : <input aria-label={PARAM_LABELS[name] ?? name} type={kind === 'date' ? 'date' : 'number'} min={kind === 'int' ? 1 : undefined} max={kind === 'int' ? 400 : undefined} value={params[name]} disabled={running}
              onChange={event => setParams({ ...params, [name]: event.target.value })} />}
        </label>)}
        <div className="form-divider" />
        <SymbolPicker value={symbols} onChange={setSymbols} onBasket={setBasket} limit={limit} disabled={running} />
        <button className="primary" type="submit" disabled={running || !symbols.length || symbols.length > limit}>
          {running ? 'Downloading…' : symbols.length ? `Download for ${symbols.length} symbol${symbols.length === 1 ? '' : 's'}` : 'Pick symbols to download'}
        </button>
      </form>
    </Panel>

    <div className="results-column">
      {error && <ErrorBanner title="Bulk download failed" onDismiss={() => setError('')}>{error}</ErrorBanner>}
      {job ? <Panel title={`${job.label}${job.basket ? ` · ${basket?.label ?? job.basket}` : ''}`} subtitle={jobSummary(job)}
        actions={<div className="button-row">
          <JobProgress job={{ status: job.status === 'partial' ? 'succeeded' : job.status, progress: job.total ? job.done / job.total : 0, stage: job.status === 'running' ? `${job.done}/${job.total}` : undefined }} />
          {running && <button type="button" className="secondary" onClick={() => void api<BulkJob>(`v1/data/bulk/${job.id}/cancel`, { method: 'POST' }).then(setJob)}>Cancel</button>}
          {jobDone(job) && job.rows > 0 && <><a className="primary" href={download(job, 'csv')} download>Download CSV</a><a className="secondary" href={download(job, 'zip')} download>ZIP · one file per symbol</a></>}
        </div>}>
        {jobDone(job) && !job.rows && <p className="fineprint bad form-body">No symbol returned data{job.error ? `: ${job.error}` : '.'}</p>}
        {failures.length > 0 && <div className="table-scroll bulk-failures"><table><caption>{failures.length} symbol{failures.length === 1 ? '' : 's'} without data</caption>
          <thead><tr><th>Symbol</th><th>Reason</th></tr></thead>
          <tbody>{failures.slice(0, 200).map(([symbol, result]) => <tr key={symbol}><td>{symbol}</td><td>{result.error}</td></tr>)}</tbody></table></div>}
      </Panel> : <Panel title="How it works">
        <ul className="fineprint form-body bulk-help">
          <li>Pick a feed, then type or paste tickers, or use an index, sector, industry, SEC industry code or your watchlist. Add and remove symbols freely.</li>
          <li>Index and sector members come from the latest SEC holdings report (N-PORT) of a fund that tracks them, so they are as of that report&apos;s date.</li>
          <li>The pull runs in the background a few symbols at a time. A symbol that fails is listed and the rest continue.</li>
          <li>Download one combined CSV with a symbol column, or a ZIP with one CSV per symbol and a manifest.</li>
        </ul>
      </Panel>}

      {jobs.length > 0 && <Panel title="Recent bulk downloads" subtitle="The newest 25 are kept">
        <div className="table-scroll"><table><thead><tr><th>Started</th><th>Feed</th><th>List</th><th>Result</th><th /></tr></thead>
          <tbody>{jobs.map(item => <tr key={item.id}>
            <td>{new Date(item.created_at).toLocaleString()}</td><td>{item.label}</td><td>{item.basket ?? 'Custom'}</td>
            <td><span className={`run-state ${item.status === 'partial' ? 'succeeded' : item.status}`}>{item.status}</span> {jobSummary(item)}</td>
            <td>{jobDone(item) && item.rows > 0 ? <span className="button-row"><a className="text-link" href={download(item, 'csv')} download>CSV</a><a className="text-link" href={download(item, 'zip')} download>ZIP</a></span> : null}</td>
          </tr>)}</tbody></table></div>
      </Panel>}
    </div>
  </div>;
}

