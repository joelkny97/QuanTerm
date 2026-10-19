"use client";

import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { api, pause } from '../../lib/api';
import { DATASET_KEY, type Dataset } from '../../lib/dataset';
import { errorMessage } from '../../lib/format';
import type { EvaluateResult, Instrument } from '../../lib/research';
import type { Job } from '../../lib/types';
import { EmptyState, ErrorBanner } from '../ui/feedback';
import { JobProgress } from '../ui/job-progress';
import { Panel } from '../ui/panel';
import { EvaluateResults } from './results';

interface Param { name: string; kind: string; default: number | string | boolean | null }
interface SdkStrategy { key: string; file: string; name: string; version: string; description: string; universe: string[]; params: Param[] }
interface Listing { path: string; strategies: SdkStrategy[]; errors: { file: string; error: string }[] }
interface CheckReport { passed: boolean; checks: { name: string; passed: boolean; detail: string }[] }

export function CustomLab({ instruments, start, end }: { instruments: Instrument[]; start: string; end: string }) {
  const router = useRouter();
  const [listing, setListing] = useState<Listing | null>(null);
  const [key, setKey] = useState('');
  const [params, setParams] = useState<Record<string, number | string | boolean>>({});
  const [report, setReport] = useState<CheckReport | null>(null);
  const [checking, setChecking] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [result, setResult] = useState<EvaluateResult | null>(null);
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const busy = job?.status === 'queued' || job?.status === 'running';
  const strategy = listing?.strategies.find(item => item.key === key);

  async function load(reload = false) {
    try {
      const value = await api<Listing>(reload ? 'v1/sdk/reload' : 'v1/sdk/strategies', reload ? { method: 'POST', body: '{}' } : {});
      setListing(value);
      setKey(current => value.strategies.some(item => item.key === current) ? current : value.strategies[0]?.key ?? '');
    } catch (e) { setError(errorMessage(e, 'Strategy SDK unavailable.')); }
  }
  useEffect(() => { void load(); return () => abort.current?.abort(); }, []);
  useEffect(() => { setParams({}); setReport(null); setResult(null); }, [key]);

  const values = () => Object.fromEntries((strategy?.params ?? []).filter(p => p.name in params).map(p => [p.name, params[p.name]]));

  async function runCheck() {
    setChecking(true); setError(''); setReport(null);
    try { setReport(await api<CheckReport>('v1/sdk/check', { method: 'POST', body: JSON.stringify({ key, params: values() }) })); }
    catch (e) { setError(errorMessage(e)); } finally { setChecking(false); }
  }

  async function evaluate() {
    abort.current?.abort();
    const controller = new AbortController(); abort.current = controller;
    setError(''); setResult(null);
    try {
      const submitted = await api<Job>('v1/sdk/evaluate', { method: 'POST', body: JSON.stringify({ key, params: values(), instruments, start, end }), signal: controller.signal });
      setJob(submitted);
      for (let attempt = 0; attempt < 600; attempt++) {
        await pause(attempt < 10 ? 250 : 700, controller.signal);
        const current = await api<Job & { result?: EvaluateResult }>(`v1/research/jobs/${submitted.id}`, { signal: controller.signal });
        setJob(current);
        if (current.status === 'succeeded') { setResult(current.result ?? null); return; }
        if (current.status === 'failed') throw new Error(current.error || 'Strategy run failed.');
        if (current.status === 'cancelled') throw new Error('The run was cancelled.');
      }
    } catch (e) { if (!controller.signal.aborted) setError(errorMessage(e, 'Strategy run failed.')); }
  }

  async function backtest() {
    if (!strategy) return;
    try {
      const saved = await api<{ id: string }>('v1/sdk/to-strategy', { method: 'POST', body: JSON.stringify({ key, params: values(), name: strategy.name }) });
      const primary = instruments[0];
      const datasetId = primary.dataset_id ?? result?.results[0]?.source.dataset_id;
      if (datasetId) {
        const dataset = await api<Dataset>(`v1/datasets/${datasetId}`);
        if (dataset.rows.length <= 2000) sessionStorage.setItem(DATASET_KEY, JSON.stringify({ rows: dataset.rows, symbol: primary.symbol, name: `${primary.symbol} · research dataset` }));
      }
      router.push(`/backtest?strategy=${saved.id}&symbol=${encodeURIComponent(primary.symbol)}`);
    } catch (e) { setError(errorMessage(e, 'Unable to save this strategy.')); }
  }

  if (!listing) return error ? <ErrorBanner>{error}</ErrorBanner> : <p className="fineprint">Loading strategy modules…</p>;
  return <>
    {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
    <Panel title="Strategy modules" subtitle={listing.path} actions={<button type="button" className="secondary" onClick={() => void load(true)}>Reload folder</button>}>
      {listing.strategies.length ? <div className="form-body">
        <label>Strategy<select aria-label="Custom strategy" value={key} onChange={e => setKey(e.target.value)}>{listing.strategies.map(item => <option key={item.key} value={item.key}>{item.name} · {item.key}</option>)}</select></label>
        {strategy && <>
          <p className="fineprint">{strategy.description || 'No description.'} {strategy.universe.length > 0 && `Also reads ${strategy.universe.join(', ')} — add them to the instruments here; backtests fetch them automatically and only show each bar once its market has closed.`}</p>
          {strategy.params.length > 0 && <div className="block-params">{strategy.params.map(param => <label key={param.name}>{param.name.replace(/_/g, ' ')}
            {typeof param.default === 'boolean'
              ? <input aria-label={`Parameter ${param.name}`} type="checkbox" checked={Boolean(params[param.name] ?? param.default)} onChange={e => setParams({ ...params, [param.name]: e.target.checked })} />
              : <input aria-label={`Parameter ${param.name}`} type={typeof param.default === 'number' ? 'number' : 'text'} step="any" value={String(params[param.name] ?? param.default ?? '')}
                onChange={e => setParams({ ...params, [param.name]: typeof param.default === 'number' ? Number(e.target.value) : e.target.value })} />}
          </label>)}</div>}
        </>}
      </div> : <EmptyState title="No strategy modules yet.">Create one with <code>.venv/bin/quanterm-sdk new my_idea</code>, then press Reload folder.</EmptyState>}
      {listing.errors.map(item => <details key={item.file} className="assumptions"><summary className="negative">{item.file} failed to load</summary><pre className="traceback">{item.error}</pre></details>)}
    </Panel>
    {strategy && <div className="results-heading">
      <div className="order-actions">
        <button type="button" className="secondary" disabled={checking || busy} onClick={() => void runCheck()}>{checking ? 'Checking…' : 'Run contract check'}</button>
        <button type="button" className="primary" disabled={busy} onClick={() => void evaluate()}>{busy ? 'Running…' : 'Evaluate strategy'}</button>
        {job && <JobProgress job={job} />}
      </div>
      <button type="button" className="secondary" disabled={busy || strategy.universe.length > 0} onClick={() => void backtest()}>Send to backtest →</button>
    </div>}
    {report && <Panel title={report.passed ? 'Contract check passed' : 'Contract check failed'} subtitle="Synthetic data: shape, range, determinism, lookahead and speed">
      <ul className="check-report">{report.checks.map(item => <li key={item.name} className={item.passed ? 'ok' : 'bad'}><b>{item.passed ? 'PASS' : 'FAIL'}</b><span>{item.name}</span><small>{item.detail}</small></li>)}</ul>
    </Panel>}
    {result && <EvaluateResults result={result} />}
  </>;
}
