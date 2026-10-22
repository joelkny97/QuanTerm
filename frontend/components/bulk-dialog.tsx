"use client";

import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api, pause } from '../lib/api';
import { FEED_HINTS, jobDone, jobSummary, type Basket, type BulkJob, type Feed, type FeedKey } from '../lib/bulk';
import { errorMessage } from '../lib/format';
import { SymbolPicker } from './symbol-picker';
import { JobProgress } from './ui/job-progress';

const isoDay = (offset: number) => new Date(Date.now() - offset * 86_400_000).toISOString().slice(0, 10);
const PARAM_LABELS: Record<string, string> = { start: 'Start date', end: 'End date', period: 'Period', limit: 'Periods per symbol', days: 'Days back', expirations: 'Expirations' };
const OPTION_LABELS: Record<string, string> = { Q: 'Quarterly', FY: 'Annual', nearest: 'Nearest only', all: 'All listed' };
const DEFAULTS: Record<string, string> = { start: isoDay(365), end: isoDay(0), period: 'Q', limit: '8', days: '30', expirations: 'nearest' };
const download = (job: BulkJob, format: 'csv' | 'zip') => `/api/v1/data/bulk/${job.id}/download?format=${format}`;

/** The page's feed for many symbols at once: opened from the symbol field once two or more tickers are selected.
 *  Runs in the background, then offers one CSV or a ZIP of per-symbol files. Portalled to the workspace root (keeping its form styles) so it never sits inside a page's form. */
export function BulkDialog({ feeds: allowed, symbols: initial, onClose }: { feeds: FeedKey[]; symbols: string[]; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [feeds, setFeeds] = useState<Feed[]>([]);
  const [feed, setFeed] = useState<FeedKey>(allowed[0]);
  const [params, setParams] = useState<Record<string, string>>(DEFAULTS);
  const [symbols, setSymbols] = useState<string[]>(initial);
  const [basket, setBasket] = useState<Basket | null>(null);
  const [job, setJob] = useState<BulkJob | null>(null);
  const [recent, setRecent] = useState<BulkJob[]>([]);
  const [error, setError] = useState('');

  const spec = feeds.find(item => item.key === feed);
  const running = !!job && !jobDone(job);
  const loadRecent = useCallback(() => api<{ jobs: BulkJob[] }>('v1/data/bulk').then(found => setRecent(found.jobs.filter(item => allowed.includes(item.feed)).slice(0, 5))).catch(() => undefined), [allowed]);

  useEffect(() => {
    ref.current?.showModal();
    api<{ feeds: Feed[] }>('v1/data/bulk/feeds').then(found => setFeeds(found.feeds)).catch(failure => setError(errorMessage(failure, 'The data service is unavailable.')));
    void loadRecent();
  }, [loadRecent]);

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
      void loadRecent();
    })().catch(failure => { if ((failure as Error).name !== 'AbortError') setError(errorMessage(failure)); });
    return () => controller.abort();
  }, [job?.id, loadRecent]); // eslint-disable-line react-hooks/exhaustive-deps

  async function start() {
    if (!spec) return;
    setError('');
    try {
      const chosen = Object.fromEntries(Object.keys(spec.params).map(name => [name, params[name]]).filter(([, value]) => value));
      setJob(await api<BulkJob>('v1/data/bulk', { method: 'POST', body: JSON.stringify({ feed, symbols, params: chosen, basket: basket?.key ?? null }) }));
    } catch (failure) { setError(errorMessage(failure, 'Unable to start the download.')); }
  }

  const limit = spec?.max_symbols ?? 600;
  const failures = Object.entries(job?.results ?? {}).filter(([, result]) => !result.ok);
  return createPortal(<dialog ref={ref} className="bulk-dialog" aria-label="Bulk download" onClose={onClose} onCancel={event => { if (running) event.preventDefault(); }}>
    <div className="bulk-dialog-head">
      <div><h2>Bulk download</h2><p>{spec?.label ?? FEED_HINTS[feed]} for {symbols.length} symbol{symbols.length === 1 ? '' : 's'}</p></div>
      <button type="button" className="text-button" aria-label="Close bulk download" onClick={() => ref.current?.close()}>Close</button>
    </div>
    <div className="bulk-dialog-body">
      <div className="form-body">
        {allowed.length > 1 && <label>Data feed<select value={feed} disabled={running} onChange={event => setFeed(event.target.value as FeedKey)}>
          {allowed.map(key => <option key={key} value={key}>{feeds.find(item => item.key === key)?.label ?? key}</option>)}
        </select></label>}
        <p className="fineprint">{FEED_HINTS[feed]}</p>
        {spec && Object.keys(spec.params).length > 0 && <div className="field-pair">{Object.entries(spec.params).map(([name, kind]) => <label key={name}>{PARAM_LABELS[name] ?? name}
          {Array.isArray(kind)
            ? <select aria-label={PARAM_LABELS[name] ?? name} value={params[name]} disabled={running} onChange={event => setParams({ ...params, [name]: event.target.value })}>{kind.map(option => <option key={option} value={option}>{OPTION_LABELS[option] ?? option}</option>)}</select>
            : <input aria-label={PARAM_LABELS[name] ?? name} type={kind === 'date' ? 'date' : 'number'} min={kind === 'int' ? 1 : undefined} max={kind === 'int' ? 400 : undefined} value={params[name]} disabled={running}
              onChange={event => setParams({ ...params, [name]: event.target.value })} />}
        </label>)}</div>}
        <SymbolPicker value={symbols} onChange={setSymbols} onBasket={setBasket} limit={limit} disabled={running} />
      </div>

      {error && <p className="fineprint bad" role="alert">{error}</p>}
      {job && <section className="bulk-result" aria-label="Bulk download progress">
        <div className="button-row">
          <JobProgress job={{ status: job.status === 'partial' ? 'succeeded' : job.status, progress: job.total ? job.done / job.total : 0, stage: job.status === 'running' ? `${job.done}/${job.total}` : undefined }} />
          <span className="fineprint">{jobSummary(job)}</span>
        </div>
        {jobDone(job) && !job.rows && <p className="fineprint bad">No symbol returned data{job.error ? `: ${job.error}` : '.'}</p>}
        {failures.length > 0 && <details className="bulk-failures"><summary>{failures.length} symbol{failures.length === 1 ? '' : 's'} without data</summary>
          <ul>{failures.slice(0, 200).map(([symbol, result]) => <li key={symbol}><b>{symbol}</b> {result.error}</li>)}</ul></details>}
      </section>}
      {recent.length > 0 && <details className="bulk-recent"><summary>Recent bulk downloads</summary><ul>{recent.map(item => <li key={item.id}>
        <span>{new Date(item.created_at).toLocaleString()} · {item.label} · {item.basket ?? 'custom'} · {jobSummary(item)}</span>
        {jobDone(item) && item.rows > 0 && <span className="button-row"><a className="text-link" href={download(item, 'csv')} download>CSV</a><a className="text-link" href={download(item, 'zip')} download>ZIP</a></span>}
      </li>)}</ul></details>}
    </div>
    <div className="bulk-dialog-foot button-row">
      {running && <button type="button" className="secondary" onClick={() => void api<BulkJob>(`v1/data/bulk/${job!.id}/cancel`, { method: 'POST' }).then(setJob)}>Cancel</button>}
      {job && jobDone(job) && job.rows > 0 && <><a className="primary" href={download(job, 'csv')} download>Download CSV</a><a className="secondary" href={download(job, 'zip')} download>ZIP · one file per symbol</a></>}
      <button type="button" className={job && jobDone(job) && job.rows > 0 ? 'secondary' : 'primary'} disabled={running || !spec || !symbols.length || symbols.length > limit} onClick={() => void start()}>
        {running ? 'Downloading…' : job ? 'Run again' : `Start download · ${symbols.length} symbols`}
      </button>
    </div>
  </dialog>, document.querySelector('.workspace') ?? document.body);
}
