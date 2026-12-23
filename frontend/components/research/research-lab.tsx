"use client";

import { useRouter, useSearchParams } from 'next/navigation';
import { FormEvent, useEffect, useRef, useState } from 'react';
import { api, pause } from '../../lib/api';
import { DATASET_KEY, type Dataset } from '../../lib/dataset';
import { errorMessage } from '../../lib/format';
import { isSymbol } from '../../lib/nav';
import { FRONTIER_LIMIT, LAB_LIMIT, parseWeights, TEMPLATES, type Catalog, type EvaluateResult, type Instrument, type Pipeline, type Session, type StatsResult } from '../../lib/research';
import type { Job } from '../../lib/types';
import { EmptyState, ErrorBanner } from '../ui/feedback';
import { JobProgress } from '../ui/job-progress';
import { Panel } from '../ui/panel';
import { ButtonTabs } from '../ui/tabs';
import { PipelineEditor } from './pipeline-editor';
import { CustomLab } from './custom-lab';
import { FrontierLab } from './frontier-lab';
import { MlLab } from './ml-lab';
import { EvaluateResults, StatsResults } from './results';

type Mode = 'rules' | 'stats' | 'ml' | 'custom' | 'portfolio';
type ResearchJob = Job & { result?: EvaluateResult | StatsResult | null };
type DatasetSummary = { id: string; symbol: string; source: string; row_count: number; created_at: string };
const MODES = [['rules', 'Rules builder'], ['stats', 'Statistics'], ['ml', 'ML model'], ['custom', 'Custom code'], ['portfolio', 'Portfolio']] as const;
const TRANSFORMS = [['log_price', 'Log price'], ['price', 'Price'], ['returns', 'Returns']] as const;

/** Calendar date in the viewer's time zone (UTC dates can run a day ahead of exchanges). */
function isoDate(date: Date) { return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 10); }

export function ResearchLab() {
  const router = useRouter();
  const params = useSearchParams();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [mode, setMode] = useState<Mode>('rules');
  const [initialWeights, setInitialWeights] = useState<Record<string, number> | undefined>(undefined);
  const [instruments, setInstruments] = useState<Instrument[]>([{ symbol: 'SPY' }]);
  const [draft, setDraft] = useState('');
  const [start, setStart] = useState(() => isoDate(new Date(Date.now() - 3 * 365 * 864e5)));
  const [end, setEnd] = useState(() => isoDate(new Date()));
  const [pipeline, setPipeline] = useState<Pipeline>(TEMPLATES[0].pipeline());
  const [test, setTest] = useState('stationarity');
  const [transform, setTransform] = useState('log_price');
  const [nlags, setNlags] = useState(20);
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [session, setSession] = useState<{ id: string; name: string } | null>(null);
  const [sessionName, setSessionName] = useState('Untitled research');
  const [job, setJob] = useState<ResearchJob | null>(null);
  const [result, setResult] = useState<EvaluateResult | StatsResult | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const abort = useRef<AbortController | null>(null);
  const busy = job?.status === 'queued' || job?.status === 'running';
  const limit = mode === 'portfolio' ? FRONTIER_LIMIT : LAB_LIMIT;
  /** Other modes take the first eight instruments; the frontier optimizer takes up to thirty. */
  const active = mode === 'portfolio' ? instruments : instruments.slice(0, LAB_LIMIT);
  const symbols = active.map(item => item.symbol);

  useEffect(() => {
    const portfolio = params.get('mode') === 'portfolio';
    if (portfolio) {
      setMode('portfolio');
      setInitialWeights(parseWeights(params.get('weights')));
      if (/^\d{4}-\d{2}-\d{2}$/.test(params.get('start') ?? '')) setStart(params.get('start') as string);
      if (/^\d{4}-\d{2}-\d{2}$/.test(params.get('end') ?? '')) setEnd(params.get('end') as string);
    }
    const requested = (params.get('symbols') ?? '').split(',').map(value => value.trim().toUpperCase()).filter(isSymbol).slice(0, portfolio ? FRONTIER_LIMIT : LAB_LIMIT);
    const datasetIds = (params.get('datasets') ?? '').split(',');
    if (requested.length) setInstruments(requested.map((symbol, index) => /^[a-f0-9]{32}$/.test(datasetIds[index] ?? '') ? { symbol, dataset_id: datasetIds[index] } : { symbol }));
    Promise.all([api<Catalog>('v1/research/blocks'), api<{ datasets: DatasetSummary[] }>('v1/datasets'), api<{ sessions: Session[] }>('v1/research/sessions')])
      .then(([blocks, saved, list]) => { setCatalog(blocks); setDatasets(saved.datasets); setSessions(list.sessions); })
      .catch(e => setError(errorMessage(e, 'Research service unavailable.')));
    return () => abort.current?.abort();
    // Query parameters seed the first view only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function addInstrument(event: FormEvent) {
    event.preventDefault();
    const symbol = draft.trim().toUpperCase();
    if (!isSymbol(symbol)) { setError('Enter a valid symbol, e.g. SPY, ^GSPC, EURUSD=X, BTC-USD.'); return; }
    if (instruments.some(item => item.symbol === symbol) || instruments.length >= limit) { setError(limit === LAB_LIMIT ? 'Use up to eight distinct instruments.' : `Use up to ${limit} distinct instruments.`); return; }
    setInstruments([...instruments, { symbol }]); setDraft(''); setError('');
  }

  async function run() {
    abort.current?.abort();
    const controller = new AbortController(); abort.current = controller;
    setError(''); setNotice(''); setResult(null);
    const body = mode === 'rules'
      ? { instruments: active, start, end, pipeline }
      : { instruments: active, start, end, test, params: { ...(['stationarity', 'cointegration', 'autocorrelation'].includes(test) ? { transform: test === 'autocorrelation' && transform === 'log_price' ? 'returns' : transform } : {}), ...(test === 'autocorrelation' ? { nlags } : {}) } };
    try {
      const submitted = await api<ResearchJob>(`v1/research/${mode === 'rules' ? 'evaluate' : 'stats'}`, { method: 'POST', body: JSON.stringify(body), signal: controller.signal });
      setJob(submitted);
      for (let attempt = 0; attempt < 600; attempt++) {
        await pause(attempt < 10 ? 250 : 700, controller.signal);
        const current = await api<ResearchJob>(`v1/research/jobs/${submitted.id}`, { signal: controller.signal });
        setJob(current);
        if (current.status === 'succeeded') { setResult(current.result ?? null); return; }
        if (current.status === 'failed') throw new Error(current.error || 'Research job failed.');
        if (current.status === 'cancelled') throw new Error('The research job was cancelled.');
      }
      throw new Error('The research job is still running; check the jobs tray.');
    } catch (e) {
      if (!controller.signal.aborted) setError(errorMessage(e, 'Unable to run research.'));
    }
  }

  function state() {
    return { instruments, start, end, pipeline, test, params: { transform, nlags } };
  }
  async function saveSession(): Promise<string | null> {
    try {
      const saved = session
        ? await api<Session>(`v1/research/sessions/${session.id}`, { method: 'PATCH', body: JSON.stringify({ name: sessionName, mode, state: state() }) })
        : await api<Session>('v1/research/sessions', { method: 'POST', body: JSON.stringify({ name: sessionName, mode, state: state() }) });
      setSession({ id: saved.id, name: saved.name });
      setSessions((await api<{ sessions: Session[] }>('v1/research/sessions')).sessions);
      setNotice(`Saved “${saved.name}”.`);
      return saved.id;
    } catch (e) { setError(errorMessage(e, 'Unable to save the session.')); return null; }
  }
  async function openSession(id: string) {
    if (!id) return;
    try {
      const saved = await api<Session>(`v1/research/sessions/${id}`);
      setSession({ id: saved.id, name: saved.name }); setSessionName(saved.name);
      setMode(saved.mode === 'stats' || saved.mode === 'ml' || saved.mode === 'custom' || saved.mode === 'portfolio' ? saved.mode : 'rules');
      const s = saved.state;
      if (s.instruments?.length) setInstruments(s.instruments);
      if (s.start) setStart(s.start);
      if (s.end) setEnd(s.end);
      if (s.pipeline) setPipeline(s.pipeline);
      if (s.test) setTest(s.test);
      if (s.params?.transform) setTransform(String(s.params.transform));
      setResult(null); setJob(null); setNotice(`Opened “${saved.name}”.`);
    } catch (e) { setError(errorMessage(e)); }
  }

  async function sendToBacktest() {
    const id = await saveSession();
    if (!id) return;
    try {
      const strategy = await api<{ id: string; name: string }>(`v1/research/sessions/${id}/to-strategy`, { method: 'POST', body: JSON.stringify({ name: sessionName }) });
      const primary = instruments[0];
      const evaluated = result?.kind === 'evaluate' ? result.results.find(item => item.symbol === primary.symbol) : undefined;
      const datasetId = primary.dataset_id ?? evaluated?.source.dataset_id;
      if (datasetId) {
        const dataset = await api<Dataset>(`v1/datasets/${datasetId}`);
        if (dataset.backtest_ready !== false && dataset.rows.length <= 2000) {
          sessionStorage.setItem(DATASET_KEY, JSON.stringify({ rows: dataset.rows, symbol: primary.symbol, name: `${primary.symbol} · research dataset` }));
        }
      }
      router.push(`/backtest?strategy=${strategy.id}&symbol=${encodeURIComponent(primary.symbol)}`);
    } catch (e) { setError(errorMessage(e, 'Unable to create a strategy from this pipeline.')); }
  }

  if (!catalog) return error ? <ErrorBanner>{error}</ErrorBanner> : <p className="fineprint">Loading research tools…</p>;
  const testSpec = catalog.tests.find(item => item.name === test);

  return <div className="research-layout lab">
    <aside>
      <Panel title="Instruments" subtitle={mode === 'portfolio' ? `Up to ${FRONTIER_LIMIT}; the portfolio to optimize` : 'Up to eight; first instrument is primary'}>
        <div className="form-body">
          <ul className="chip-list">{instruments.map((item, index) => <li key={item.symbol} className="chip">
            <b>{item.symbol}</b>{index === 0 && mode !== 'portfolio' && <span className="muted">primary</span>}{index >= LAB_LIMIT && mode !== 'portfolio' && <span className="muted">portfolio only</span>}
            <select aria-label={`${item.symbol} data`} value={item.dataset_id ?? ''} onChange={event => setInstruments(instruments.map(other => other.symbol === item.symbol ? { symbol: item.symbol, ...(event.target.value ? { dataset_id: event.target.value } : {}) } : other))}>
              <option value="">Fetch daily history</option>
              {datasets.filter(d => d.symbol === item.symbol).map(d => <option key={d.id} value={d.id}>Saved · {d.row_count} bars · {d.id.slice(0, 6)}</option>)}
            </select>
            <button type="button" className="remove" aria-label={`Remove ${item.symbol}`} disabled={instruments.length === 1} onClick={() => setInstruments(instruments.filter(other => other !== item))}>×</button>
          </li>)}</ul>
          <form className="inline-form" onSubmit={addInstrument}><input aria-label="Add instrument" placeholder="Add symbol (QQQ, ^N225, GC=F…)" value={draft} onChange={event => setDraft(event.target.value)} /><button className="secondary">Add</button></form>
          <div className="field-pair"><label>Start<input type="date" value={start} onChange={event => setStart(event.target.value)} /></label><label>End<input type="date" value={end} onChange={event => setEnd(event.target.value)} /></label></div>
          <p className="fineprint">Fetched history is saved to the library for reproducibility. Saved datasets ignore the provider.</p>
        </div>
      </Panel>
      <Panel title="Session">
        <div className="form-body">
          <label>Name<input value={sessionName} maxLength={80} onChange={event => setSessionName(event.target.value)} /></label>
          <div className="order-actions"><button type="button" className="secondary" onClick={() => void saveSession()}>{session ? 'Save' : 'Save session'}</button>
            {session && <button type="button" className="secondary" onClick={() => { setSession(null); setSessionName(`${sessionName} copy`); setNotice('Next save creates a new session.'); }}>Duplicate</button>}</div>
          <label>Open saved<select aria-label="Open saved session" value={session?.id ?? ''} onChange={event => void openSession(event.target.value)}>
            <option value="">Choose a session</option>{sessions.map(item => <option key={item.id} value={item.id}>{item.name} · {item.mode}</option>)}
          </select></label>
          {session && <p className="fineprint">Session id <code>{session.id.slice(0, 8)}…</code> · <a className="text-link" href={`/assistant?ref=session:${session.id}`}>Analyze with the assistant →</a></p>}
        </div>
      </Panel>
    </aside>
    <div className="results-column">
      <ButtonTabs label="Research mode" items={MODES} active={mode} onSelect={value => { setMode(value); setResult(null); setJob(null); }} disabled={busy} />
      {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
      {notice && <p className="fineprint" role="status">{notice}</p>}
      {mode !== 'portfolio' && instruments.length > LAB_LIMIT && <p className="fineprint" role="status">This mode uses the first {LAB_LIMIT} instruments; the others are for the Portfolio mode.</p>}
      {mode === 'portfolio' ? <FrontierLab instruments={instruments} start={start} end={end} initialWeights={initialWeights} />
        : mode === 'ml' ? <MlLab catalog={catalog} instruments={active} start={start} end={end} /> : mode === 'custom' ? <CustomLab instruments={active} start={start} end={end} /> : <>
      {mode === 'rules' ? <Panel title="Pipeline" subtitle="Blocks run top to bottom on completed daily bars"
        actions={<label className="template-picker">Template<select aria-label="Pipeline template" value="" onChange={event => { const template = TEMPLATES[Number(event.target.value)]; if (template) { setPipeline(template.pipeline(symbols[1])); setResult(null); } }}>
          <option value="">Start from…</option>{TEMPLATES.map((template, index) => <option key={template.name} value={index}>{template.name}</option>)}
        </select></label>}>
        <PipelineEditor pipeline={pipeline} catalog={catalog} symbols={symbols} onChange={value => setPipeline(value)} disabled={busy} />
      </Panel> : <Panel title="Statistical test">
        <div className="book-form">
          <label>Test<select aria-label="Statistical test" value={test} onChange={event => { setTest(event.target.value); setResult(null); }}>{catalog.tests.map(item => <option key={item.name} value={item.name}>{item.label}</option>)}</select></label>
          {testSpec?.params.includes('transform') && <label>Series<select aria-label="Test series" value={transform} onChange={event => setTransform(event.target.value)}>{TRANSFORMS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>}
          {testSpec?.params.includes('nlags') && <label>Lags<input aria-label="Lags" type="number" min={1} max={60} value={nlags} onChange={event => setNlags(Number(event.target.value))} /></label>}
          {testSpec && instruments.length < testSpec.min_instruments && <p className="fineprint negative">This test needs at least {testSpec.min_instruments} instruments.</p>}
        </div>
      </Panel>}
      <div className="results-heading">
        <div className="order-actions">
          <button type="button" className="primary" disabled={busy || (mode === 'stats' && !!testSpec && instruments.length < testSpec.min_instruments)} onClick={() => void run()}>{busy ? 'Running…' : mode === 'rules' ? 'Evaluate pipeline' : 'Run test'}</button>
          {busy && job && <button type="button" className="secondary" onClick={() => void api(`v1/research/jobs/${job.id}/cancel`, { method: 'POST', body: '{}' }).catch(e => setError(errorMessage(e)))}>Cancel</button>}
          {job && <JobProgress job={job} />}
        </div>
        {mode === 'rules' && <button type="button" className="secondary" disabled={busy || !pipeline.signal} title={pipeline.signal ? 'Save as a strategy and open the backtest lab' : 'Add an entry condition first'} onClick={() => void sendToBacktest()}>Send to backtest →</button>}
      </div>
      {result?.kind === 'evaluate' && <EvaluateResults result={result} />}
      {result?.kind === 'stats' && <StatsResults result={result} />}
      {!result && !busy && <EmptyState title={mode === 'rules' ? 'Build a signal, then evaluate it.' : 'Test a statistical hypothesis.'}>
        {mode === 'rules' ? 'Chain transforms and conditions, pick an entry signal and see hit rates, forward returns, IC and signal decay across your instruments.' : 'Check stationarity, cointegration, autocorrelation, factor exposure or correlation structure before building a strategy.'}
      </EmptyState>}
      </>}
    </div>
  </div>;
}
