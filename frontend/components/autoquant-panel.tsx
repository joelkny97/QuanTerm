"use client";

import { FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import { isActive, nextStep, parseUniverse, referenceLabel, requestOf, rerunBody, verdictOf, type AutoQuantCatalog, type AutoQuantJob, type Candidate, type CandidateStatus, type KnowledgeListing, type RunRecord, type StageState, type StyleMapping, type Sweep } from '../lib/autoquant';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';
import { ButtonTabs } from './ui/tabs';

const POLL_MS = 2500;
const FAMILIES = ['technical', 'fundamental', 'options', 'social'] as const;
const EXAMPLES = [{ request: 'mean reversion in megacap tech', universe: 'AAPL, MSFT, NVDA' }, { request: 'momentum in semiconductors', universe: 'NVDA, AMD, AVGO' }];
const STAGE_LABELS: Record<string, string> = { data_pull: 'Data', qc_gate: 'QC', stat_gate: 'Stats', feature_build: 'Features', hypothesis: 'Hypothesis', optimize: 'Solver', backtest_gate: 'Backtest', signal_gen: 'Signal' };
type Tab = 'run' | 'candidates' | 'sweeps' | 'knowledge';

const fmt = (value: unknown, digits = 2) => typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '—';
const tone = (status: string) => ['passed', 'succeeded', 'paper', 'candidate', 'live_eligible'].includes(status) ? 'ok' : ['rejected', 'failed', 'error', 'retired'].includes(status) ? 'bad' : '';
const weightsText = (weights: Record<string, number> | undefined, sep = ' · ') => Object.entries(weights ?? {}).map(([symbol, weight]) => `${symbol} ${(weight * 100).toFixed(0)}%`).join(sep);
const when = (iso: string | null) => iso ? new Date(iso).toLocaleString() : 'never';

/** AutoQuant as a whole section of the assistant: a runs rail, then tabs for the selected run (or a new one), candidates and sweeps. */
export function AutoQuantSection() {
  const [catalog, setCatalog] = useState<AutoQuantCatalog | null>(null);
  const [unavailable, setUnavailable] = useState('');
  const [jobs, setJobs] = useState<AutoQuantJob[]>([]);
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [sweeps, setSweeps] = useState<Sweep[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<AutoQuantJob | null>(null);
  const [tab, setTab] = useState<Tab>('run');
  const [railOpen, setRailOpen] = useState(false);
  const [error, setError] = useState('');

  const loadCatalog = useCallback(() => api<AutoQuantCatalog>('v1/autoquant/catalog').then(found => { setCatalog(found); setUnavailable(''); })
    .catch(failure => setUnavailable(errorMessage(failure, 'The AutoQuant service is unavailable.'))), []);
  const loadJobs = useCallback(() => api<{ runs: AutoQuantJob[] }>('v1/autoquant/runs').then(found => setJobs(found.runs)).catch(() => undefined), []);
  const loadCandidates = useCallback(() => api<{ candidates: Candidate[] }>('v1/autoquant/candidates').then(found => setCandidates(found.candidates)).catch(() => undefined), []);
  const loadSweeps = useCallback(() => api<{ sweeps: Sweep[] }>('v1/autoquant/sweeps').then(found => setSweeps(found.sweeps)).catch(() => undefined), []);
  const loadDetail = useCallback((id: string) => api<AutoQuantJob>(`v1/autoquant/runs/${id}`).then(found => {
    setDetail(found);
    const { result: _result, ...row } = found;  // keep the rail's row in step with the detail it just loaded
    setJobs(previous => previous.map(item => item.id === row.id ? { ...item, ...row } : item));
  }).catch(failure => setError(errorMessage(failure))), []);

  useEffect(() => { void loadCatalog(); void loadJobs(); void loadCandidates(); void loadSweeps(); }, [loadCatalog, loadJobs, loadCandidates, loadSweeps]);

  // Poll only while something is queued or running; when it settles, refresh the candidates and the quota once.
  const active = jobs.some(isActive) || (detail ? isActive(detail) : false);
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => { void loadJobs(); if (selected) void loadDetail(selected); }, POLL_MS);
    return () => { window.clearInterval(timer); void loadCandidates(); void loadCatalog(); };
  }, [active, selected, loadJobs, loadDetail, loadCandidates, loadCatalog]);

  function open(id: string | null) {
    setSelected(id); setDetail(null); setTab('run'); setRailOpen(false);
    if (id) void loadDetail(id);
  }

  async function call<T>(path: string, body?: unknown, method = 'POST'): Promise<T | null> {
    setError('');
    try { return await api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) }); }
    catch (failure) { setError(errorMessage(failure)); return null; }
  }

  async function submit(body: unknown) {
    const job = await call<AutoQuantJob>('v1/autoquant/runs', body);
    if (!job) return false;
    setJobs(previous => [job, ...previous.filter(item => item.id !== job.id)]);
    open(job.id); void loadCatalog();
    return true;
  }

  async function cancel(id: string) {
    const job = await call<AutoQuantJob>(`v1/autoquant/runs/${id}/cancel`, {});
    if (job) { setDetail(job); void loadJobs(); }
  }

  async function promote(candidate: Candidate, to: CandidateStatus) {
    const what = to === 'retired' ? `Retire this candidate${candidate.signals?.length ? ' and pause its paper signals' : ''}?` : `Promote ${candidate.feature} from ${candidate.status} to ${to.replace('_', ' ')}?`;
    let note = '';
    if (to === 'candidate' || to === 'live_eligible') {
      note = window.prompt(`${what}\n\nWrite why (at least 20 characters); it is kept in the approval record.`)?.trim() ?? '';
      if (!note) return;
    } else if (!window.confirm(what + (to === 'paper' ? '\n\nThis arms paper signals for its symbols.' : ''))) return;
    const saved = await call<Candidate>(`v1/autoquant/candidates/${candidate.id}/promote`, { to, confirm: true, note });
    if (saved) setCandidates(previous => previous.map(item => item.id === saved.id ? saved : item));
  }

  async function saveSweep(body: unknown) {
    const made = await call<Sweep>('v1/autoquant/sweeps', body);
    if (made) { setSweeps(previous => [...previous, made]); setTab('sweeps'); }
    return !!made;
  }

  async function sweepFromRun(run: RunRecord) {
    const name = window.prompt('Name this sweep', run.request.slice(0, 80))?.trim();
    if (!name) return;
    const hours = Number(window.prompt('Run it every how many hours? (1–720)', '24'));
    if (!Number.isFinite(hours) || hours <= 0) return;
    await saveSweep({ name, every_hours: hours, request: rerunBody(run) });
  }

  async function updateSweep(sweep: Sweep, change: Partial<Pick<Sweep, 'enabled'>>) {
    const replace = (next: Sweep) => setSweeps(previous => previous.map(item => item.id === next.id ? next : item));
    replace({ ...sweep, ...change });  // the switch moves at once; a failed save puts it back
    const saved = await call<Sweep>(`v1/autoquant/sweeps/${sweep.id}`, change, 'PATCH');
    replace(saved ?? sweep);
  }

  async function runSweep(sweep: Sweep) {
    const saved = await call<Sweep>(`v1/autoquant/sweeps/${sweep.id}/run`, {});
    if (!saved) { void loadSweeps(); return; }
    setSweeps(previous => previous.map(item => item.id === saved.id ? saved : item));
    void loadJobs(); void loadCatalog();
    if (saved.last_job_id) open(saved.last_job_id);
  }

  async function deleteSweep(sweep: Sweep) {
    if (!window.confirm(`Delete the sweep "${sweep.name}"? Runs it already started are kept.`)) return;
    if (await call(`v1/autoquant/sweeps/${sweep.id}`, undefined, 'DELETE')) setSweeps(previous => previous.filter(item => item.id !== sweep.id));
  }

  if (unavailable) return <div className="autoquant-section"><ErrorBanner title="AutoQuant unavailable">{unavailable} Start the API with the AutoQuant routes (see docs/autoquant/runbook.md), then switch the agent mode again.</ErrorBanner></div>;
  const live = candidates.filter(item => item.status !== 'retired').length;
  return <div className="autoquant-section">
    <StatusStrip catalog={catalog} running={jobs.filter(isActive).length} />
    <div className={`assistant-layout ${railOpen ? 'list-open' : ''}`}>
      <aside className="conversation-list autoquant-rail" aria-label="AutoQuant runs">
        <button type="button" className="secondary" onClick={() => open(null)}>+ New run</button>
        {jobs.length === 0 ? <p className="fineprint">Runs you start appear here.</p>
          : <ul>{jobs.map(job => <li key={job.id} className={job.id === selected ? 'active' : ''}>
              <button type="button" className="conversation-open autoquant-run-row" aria-current={job.id === selected ? 'true' : undefined} onClick={() => open(job.id)}>
                <strong>{requestOf(job)}</strong>
                <small>{job.symbol} · {new Date(job.created_at).toLocaleString()}</small>
                <span className={`status-pill ${tone(verdictOf(job))}`}>{isActive(job) && job.stage && job.stage !== job.status ? STAGE_LABELS[job.stage] ?? job.stage : verdictOf(job)}</span>
              </button>
            </li>)}</ul>}
      </aside>
      <div className="results-column">
        <div className="autoquant-tabs">
          <button type="button" className="secondary assistant-list-toggle" aria-expanded={railOpen} onClick={() => setRailOpen(!railOpen)}>Runs{jobs.length ? ` (${jobs.length})` : ''}</button>
          <ButtonTabs label="AutoQuant views" active={tab} onSelect={setTab}
            items={[['run', selected ? 'Run' : 'New run'], ['candidates', `Candidates${live ? ` (${live})` : ''}`], ['sweeps', `Sweeps${sweeps.length ? ` (${sweeps.length})` : ''}`], ['knowledge', 'Knowledge']]} />
        </div>
        {error && <ErrorBanner title="AutoQuant" onDismiss={() => setError('')}>{error}</ErrorBanner>}
        {tab === 'run' && (selected
          ? <RunDetail job={detail} catalog={catalog} onCancel={() => void cancel(selected)} onRerun={run => void submit(rerunBody(run))} onSweep={run => void sweepFromRun(run)} />
          : <RunForm catalog={catalog} variant="run" onSubmit={submit} />)}
        {tab === 'candidates' && <Candidates candidates={candidates} paperAllowed={catalog?.mode_cap === 'paper'} onOpenRun={runId => {
          const job = jobs.find(item => item.result?.run_id === runId || item.id === runId); if (job) open(job.id);
        }} onPromote={(candidate, to) => void promote(candidate, to)} />}
        {tab === 'sweeps' && <Sweeps sweeps={sweeps} catalog={catalog} onCreate={saveSweep} onToggle={(sweep, enabled) => void updateSweep(sweep, { enabled })}
          onRun={sweep => void runSweep(sweep)} onDelete={sweep => void deleteSweep(sweep)} onOpenRun={id => open(id)} />}
        {tab === 'knowledge' && <Knowledge />}
      </div>
    </div>
  </div>;
}

/** What this server allows: mode cap, today's quota, backend and history depth. */
function StatusStrip({ catalog, running }: { catalog: AutoQuantCatalog | null; running: number }) {
  if (!catalog) return <p className="fineprint autoquant-strip">Loading the AutoQuant catalog…</p>;
  const left = catalog.daily_cap - catalog.runs_today;
  const items: [string, string, string][] = [
    ['Mode cap', catalog.mode_cap, catalog.mode_cap === 'paper' ? 'ok' : ''],
    ['Runs today', `${catalog.runs_today} of ${catalog.daily_cap}`, left <= 0 ? 'bad' : ''],
    ['Running', String(running), running ? 'ok' : ''],
    ['History', `${catalog.config.history_days} days`, ''],
    ['Backend', catalog.backend, ''],
  ];
  return <dl className="autoquant-strip" aria-label="AutoQuant status">{items.map(([label, value, state]) => <div key={label} className={state}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

/** The run's stages as a left-to-right chain: done, current, stopped or skipped. */
function Pipeline({ stages }: { stages: Pick<StageState, 'name' | 'gate' | 'status'>[] }) {
  return <ol className="autoquant-pipeline" aria-label="Pipeline">{stages.map(stage => <li key={stage.name} className={stage.status} title={`${stage.name}: ${stage.status}`}>
    <span>{STAGE_LABELS[stage.name] ?? stage.name}</span>{stage.gate && <small>gate</small>}
  </li>)}</ol>;
}

function RunForm({ catalog, variant, onSubmit }: { catalog: AutoQuantCatalog | null; variant: 'run' | 'sweep'; onSubmit: (body: unknown) => Promise<boolean> }) {
  const [name, setName] = useState('');
  const [hours, setHours] = useState('24');
  const [request, setRequest] = useState('');
  const [universe, setUniverse] = useState('');
  const [families, setFamilies] = useState<string[]>(['technical']);
  const [model, setModel] = useState<'off' | 'auto'>('off');
  const [mode, setMode] = useState<'shadow' | 'paper'>('shadow');
  const [busy, setBusy] = useState(false);
  const sweep = variant === 'sweep';
  const symbols = parseUniverse(universe);
  const counts = Object.fromEntries(FAMILIES.map(family => [family, catalog?.features.filter(feature => feature.universe === family).length ?? 0]));
  const quotaLeft = catalog ? catalog.daily_cap - catalog.runs_today : null;
  const ready = request.trim() && symbols.length && families.length && (!sweep || (name.trim() && Number(hours) >= 1));

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    const run = { request: request.trim(), universe: symbols, config: { feature_universes: families, model, mode } };
    const ok = await onSubmit(sweep ? { name: name.trim(), every_hours: Number(hours), request: run } : run);
    setBusy(false);
    if (ok) { setRequest(''); setName(''); }
  }

  const toggle = (family: string) => setFamilies(previous => previous.includes(family) ? previous.filter(item => item !== family) : [...previous, family]);
  const style = useStyle(request);
  const missing = style ? style.families.filter(family => !families.includes(family)) : [];
  return <Panel title={sweep ? 'New sweep' : 'New research run'} label={sweep ? 'New AutoQuant sweep' : 'New AutoQuant run'}
    subtitle={sweep ? 'A saved request that runs on a schedule, as you, within your daily quota.' : 'Describe an idea and a universe. The workflow pulls data, runs every gate in order and stops at the first one that says no.'}>
    <div className="panel-body">
    {!sweep && catalog && <Pipeline stages={catalog.stages.map(stage => ({ ...stage, status: 'pending' as const }))} />}
    <form className="autoquant-form" onSubmit={event => void send(event)}>
      {sweep && <label>Name<input value={name} maxLength={80} placeholder="Nightly megacap mean reversion" disabled={busy} onChange={event => setName(event.target.value)} /></label>}
      {sweep && <label>Every (hours)<input type="number" min={1} max={720} value={hours} disabled={busy} onChange={event => setHours(event.target.value)} /></label>}
      <label>Idea<input value={request} maxLength={500} placeholder="e.g. mean reversion in megacap tech" disabled={busy} onChange={event => setRequest(event.target.value)} /></label>
      <label>Universe<input value={universe} placeholder="AAPL, MSFT, NVDA" disabled={busy} onChange={event => setUniverse(event.target.value)} /></label>
      {style && <p className="autoquant-style" role="status">
        <span className="section-label">Style · {style.id.replace(/_/g, ' ')}</span>
        {style.text}{' '}
        {missing.length > 0 && <button type="button" className="text-button" disabled={busy} onClick={() => setFamilies(previous => [...previous, ...missing])}>Add {missing.join(' and ')} features</button>}
      </p>}
      <fieldset className="autoquant-families" disabled={busy}>
        <legend>Feature families</legend>
        {FAMILIES.map(family => <label key={family}><input type="checkbox" checked={families.includes(family)} onChange={() => toggle(family)} />{family}{counts[family] ? ` (${counts[family]})` : ''}</label>)}
      </fieldset>
      <div className="autoquant-options">
        <label>Agents<select value={model} disabled={busy} onChange={event => setModel(event.target.value as 'off' | 'auto')}>
          <option value="off">Rules only (no model)</option><option value="auto">Use the assistant&apos;s model</option></select></label>
        <label>Mode<select value={mode} disabled={busy} onChange={event => setMode(event.target.value as 'shadow' | 'paper')}>
          <option value="shadow">Shadow: report only</option><option value="paper" disabled={catalog?.mode_cap !== 'paper'}>Paper: arm paper signals{catalog?.mode_cap !== 'paper' ? ' (disabled on this server)' : ''}</option></select></label>
        <button className="primary" type="submit" disabled={busy || !ready || (!sweep && quotaLeft === 0)}>
          {busy ? 'Saving…' : sweep ? 'Save sweep' : quotaLeft === 0 ? 'Daily limit reached' : 'Start run'}</button>
      </div>
      {!request && <span className="chips">{EXAMPLES.map(example => <button key={example.request} type="button" className="chip-button" onClick={() => { setRequest(example.request); setUniverse(example.universe); }}>{example.request}</button>)}</span>}
      {!sweep && <p className="fineprint">Every number comes from QuanTerm&apos;s code: the model, when used, only picks from fixed options. Runs on real symbols usually end <em>rejected</em>; that is the gates working. Research only, not investment advice.</p>}
    </form>
    </div>
  </Panel>;
}

function RunDetail({ job, catalog, onCancel, onRerun, onSweep }: { job: AutoQuantJob | null; catalog: AutoQuantCatalog | null; onCancel: () => void; onRerun: (run: RunRecord) => void; onSweep: (run: RunRecord) => void }) {
  if (!job) return <Panel title="Run" label="AutoQuant run"><p className="fineprint panel-body">Loading…</p></Panel>;
  const run = job.result;
  const verdict = verdictOf(job);
  // Until the record arrives, show the catalog's chain with the job's current stage marked running.
  const stages = run?.stages ?? (catalog?.stages ?? []).map(stage => ({ ...stage, status: (stage.name === job.stage ? 'running' : 'pending') as StageState['status'] }));
  return <Panel title={requestOf(job)} label="AutoQuant run" subtitle={`${job.symbol} · started ${new Date(job.created_at).toLocaleString()} · job ${job.id.slice(0, 8)}`}
    actions={<span className="autoquant-run-actions">
      <span className={`status-pill ${tone(verdict)}`}>{verdict}</span>
      {isActive(job) && <button type="button" className="secondary" onClick={onCancel}>Cancel</button>}
      {run && <button type="button" className="secondary" onClick={() => onRerun(run)}>Run again</button>}
      {run && <button type="button" className="secondary" onClick={() => onSweep(run)}>Save as sweep</button>}
    </span>}>
    <div className="panel-body">
    {stages.length > 0 && <Pipeline stages={stages} />}
    {job.error && <p className="fineprint bad">{job.error}</p>}
    {!run ? <p className="fineprint">{isActive(job) ? 'Working… stage summaries appear when the run finishes.' : 'No run record.'}</p> : <>
      {run.summary && <p className="autoquant-summary">{run.summary}</p>}
      {run.candidate && <div className="autoquant-candidate">
        <span className="section-label">Candidate · {run.candidate.mode}</span>
        <p>{run.candidate.feature} ({run.candidate.direction}) · out-of-sample Sharpe {fmt(run.candidate.oos_sharpe)} · deflated Sharpe {fmt(run.candidate.deflated_sharpe, 3)}</p>
        <small>{weightsText(run.candidate.weights)}</small>
      </div>}
      {run.knowledge?.mapping && <p className="fineprint autoquant-knowledge-line">
        Style <strong>{run.knowledge.mapping.replace(/_/g, ' ')}</strong> · rules retrieved by {run.knowledge.mode === 'vector' ? 'vector search' : 'keyword ranking'}
        {run.knowledge.missing_families.length > 0 && <> · <span className="bad">suggested {run.knowledge.missing_families.join(' and ')} features were not enabled for this run</span></>}
      </p>}
      <ol className="autoquant-stages">{run.stages.map(stage => <li key={stage.name} className={stage.status}>
        <span className="autoquant-stage-name">{stage.name}{stage.gate && <small>gate</small>}</span>
        <span className={`status-pill ${tone(stage.status)}`}>{stage.status}</span>
        <span className="autoquant-stage-summary">{stage.summary}</span>
      </li>)}</ol>
      {run.agents.length > 0 && <details className="autoquant-agents">
        <summary>Agents · {run.budget.model_calls ?? 0} of {run.budget.max_model_calls ?? 0} model calls</summary>
        <ul>{run.agents.map((agent, index) => <li key={`${agent.agent}-${index}`}><code>{agent.agent}</code> {agent.used_model ? `used ${agent.model ?? 'the model'}` : 'rules'}{agent.note ? ` · ${agent.note}` : ''}
          {agent.references?.length ? <small> · context: {agent.references.map(referenceLabel).join(', ')}</small> : null}</li>)}</ul>
      </details>}
    </>}
    </div>
  </Panel>;
}

function Candidates({ candidates, paperAllowed, onPromote, onOpenRun }: { candidates: Candidate[]; paperAllowed: boolean; onPromote: (candidate: Candidate, to: CandidateStatus) => void; onOpenRun: (runId: string) => void }) {
  if (!candidates.length) return <EmptyState title="No candidates yet.">A run that passes every gate records a candidate here, starting in shadow mode.</EmptyState>;
  return <Panel title="Candidates" label="AutoQuant candidates"
    subtitle={`Promotion goes shadow → paper → candidate → live eligible, one step at a time${paperAllowed ? '' : '; paper is disabled while the server runs in shadow mode'}. Live eligible is a label: QuanTerm places no orders.`}>
    <div className="table-scroll autoquant-table"><table>
      <thead><tr><th>Feature</th><th>Status</th><th>OOS Sharpe</th><th>Deflated</th><th>Trades</th><th>Weights</th><th /></tr></thead>
      <tbody>{candidates.map(candidate => {
        const next = nextStep(candidate.status);
        return <tr key={candidate.id}>
          <td><button type="button" className="text-button" title={candidate.request} onClick={() => onOpenRun(candidate.run_id)}>{candidate.feature}</button> <small className="fineprint">{candidate.direction}</small></td>
          <td><span className={`status-pill ${tone(candidate.status)}`}>{candidate.status.replace('_', ' ')}</span></td>
          <td>{fmt(candidate.metrics?.oos_sharpe)}</td><td>{fmt(candidate.metrics?.deflated_sharpe, 3)}</td><td>{candidate.metrics?.oos_trades ?? '—'}</td>
          <td>{weightsText(candidate.weights, ', ')}</td>
          <td className="autoquant-row-actions">
            {next && <button type="button" className="secondary" disabled={next === 'paper' && !paperAllowed} onClick={() => onPromote(candidate, next)}>→ {next.replace('_', ' ')}</button>}
            {candidate.status !== 'retired' && <button type="button" className="text-button danger" onClick={() => onPromote(candidate, 'retired')}>Retire</button>}
          </td>
        </tr>;
      })}</tbody>
    </table></div>
  </Panel>;
}

function Sweeps({ sweeps, catalog, onCreate, onToggle, onRun, onDelete, onOpenRun }: {
  sweeps: Sweep[]; catalog: AutoQuantCatalog | null; onCreate: (body: unknown) => Promise<boolean>; onToggle: (sweep: Sweep, enabled: boolean) => void;
  onRun: (sweep: Sweep) => void; onDelete: (sweep: Sweep) => void; onOpenRun: (jobId: string) => void;
}) {
  return <>
    {sweeps.length > 0 && <Panel title="Sweeps" label="AutoQuant sweeps" subtitle="The scheduler checks for due sweeps every 15 minutes (with Celery beat running); Run now submits one immediately.">
      <div className="table-scroll autoquant-table"><table>
        <thead><tr><th>Name</th><th>Request</th><th>Every</th><th>On</th><th>Last run</th><th /></tr></thead>
        <tbody>{sweeps.map(sweep => <tr key={sweep.id}>
          <td>{sweep.name}</td>
          <td title={sweep.request.request}>{sweep.request.request} <small className="fineprint">{(sweep.request.universe ?? []).join(', ')}</small></td>
          <td>{sweep.every_hours} h</td>
          <td><label className="assistant-switch"><input type="checkbox" role="switch" aria-label={`${sweep.name} enabled`} checked={sweep.enabled} onChange={event => onToggle(sweep, event.target.checked)} /></label></td>
          <td>{sweep.last_job_id ? <button type="button" className="text-button" onClick={() => onOpenRun(sweep.last_job_id!)}>{when(sweep.last_run_at)}</button> : when(sweep.last_run_at)}
            {sweep.last_error && <small className="fineprint bad"> · {sweep.last_error}</small>}</td>
          <td className="autoquant-row-actions">
            <button type="button" className="secondary" onClick={() => onRun(sweep)}>Run now</button>
            <button type="button" className="text-button danger" onClick={() => onDelete(sweep)}>Delete</button>
          </td>
        </tr>)}</tbody>
      </table></div>
    </Panel>}
    <RunForm catalog={catalog} variant="sweep" onSubmit={onCreate} />
  </>;
}

/** The instruction mapping the request wording matches, fetched shortly after typing stops. */
function useStyle(request: string): StyleMapping | null {
  const [style, setStyle] = useState<StyleMapping | null>(null);
  useEffect(() => {
    const text = request.trim();
    if (text.length < 4) { setStyle(null); return; }
    const timer = window.setTimeout(() => {
      api<{ mapping: StyleMapping | null }>(`v1/autoquant/knowledge/map?request=${encodeURIComponent(text)}`).then(found => setStyle(found.mapping)).catch(() => setStyle(null));
    }, 350);
    return () => window.clearTimeout(timer);
  }, [request]);
  return style;
}

/** The rules and instruction mappings agents retrieve, and whether the vector index holds the current version. */
function Knowledge() {
  const [listing, setListing] = useState<KnowledgeListing | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [message, setMessage] = useState('');
  const [failed, setFailed] = useState('');
  const load = useCallback(() => api<KnowledgeListing>('v1/autoquant/knowledge').then(setListing).catch(failure => setFailed(errorMessage(failure))), []);
  useEffect(() => { void load(); }, [load]);

  async function sync() {
    setSyncing(true); setFailed(''); setMessage('');
    try {
      const done = await api<{ result: { written: number; removed: number; documents: number; model: string } }>('v1/autoquant/knowledge/sync', { method: 'POST', body: '{}' });
      setMessage(`Embedded ${done.result.written} new or changed, removed ${done.result.removed}; ${done.result.documents} documents with ${done.result.model}.`);
      void load();
    } catch (failure) { setFailed(errorMessage(failure)); }
    finally { setSyncing(false); }
  }

  if (!listing) return failed ? <ErrorBanner title="Knowledge">{failed}</ErrorBanner> : <p className="fineprint">Loading the knowledge…</p>;
  const { status } = listing;
  const current = status.indexed === status.documents;
  return <>
    <Panel title="Knowledge" label="AutoQuant knowledge"
      subtitle="Rules and instruction mappings from quanterm/autoquant/knowledge.json. Agents get the few that fit their step, within the run's context budget; every rule's probe and mapping's examples are evaluation cases."
      actions={<button type="button" className="secondary" disabled={syncing} onClick={() => void sync()}>{syncing ? 'Embedding…' : current ? 'Re-sync' : 'Sync to vector index'}</button>}>
      <div className="panel-body">
        <dl className="autoquant-strip" aria-label="Knowledge status">
          <div><dt>Rules</dt><dd>{status.rules}</dd></div>
          <div><dt>Mappings</dt><dd>{status.mappings}</dd></div>
          <div className={current ? 'ok' : 'bad'}><dt>Indexed</dt><dd>{status.indexed ?? '—'} of {status.documents}</dd></div>
          <div><dt>Retrieval</dt><dd>{status.mode}</dd></div>
          <div><dt>Version</dt><dd>{status.fingerprint}</dd></div>
        </dl>
        <p className="fineprint">{status.reason}</p>
        {message && <p className="fineprint" role="status">{message}</p>}
        {failed && <p className="fineprint bad">{failed}</p>}
      </div>
    </Panel>
    <Panel title="Instruction mappings" label="Instruction mappings" subtitle="Request wording → the features that test it. A preference passed to the agents; the evidence decides.">
      <div className="table-scroll autoquant-table"><table>
        <thead><tr><th>Style</th><th>Keywords</th><th>Families</th><th>Prefers</th><th>Direction</th></tr></thead>
        <tbody>{listing.mappings.map(mapping => <tr key={mapping.id}>
          <td title={mapping.text}>{mapping.id.replace(/_/g, ' ')}</td><td>{mapping.keywords.slice(0, 5).join(', ')}{mapping.keywords.length > 5 ? '…' : ''}</td>
          <td>{mapping.families.join(', ')}</td><td>{mapping.presets.join(', ')}</td><td>{mapping.direction ?? '—'}</td>
        </tr>)}</tbody>
      </table></div>
    </Panel>
    <Panel title="Rules" label="Rules" subtitle="What each agent must respect. Thresholds are filled from the gate defaults, so they never drift from the code.">
      <ul className="autoquant-rules">{listing.rules.map(rule => <li key={rule.id}>
        <strong>{rule.title}</strong> <small className="fineprint">for {rule.stages.map(stage => stage.replace(/_/g, ' ')).join(', ')}</small>
        <p>{rule.text}</p>
      </li>)}</ul>
    </Panel>
  </>;
}
