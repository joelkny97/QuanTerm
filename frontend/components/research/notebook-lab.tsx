"use client";

import { ChangeEvent, KeyboardEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, pause } from '../../lib/api';
import { errorMessage } from '../../lib/format';
import {
  hardware, inlineMarks, newCell, parseMarkdown, savePayload, slug, stripAnsi, taskDone, trainingSnippet,
  type Cell, type CellRun, type Notebook, type NotebookCatalog, type NotebookSummary, type NotebookTask, type Output, type Runtime, type RuntimeFile, type RuntimeKind,
} from '../../lib/notebook';
import { ErrorBanner } from '../ui/feedback';
import { Panel } from '../ui/panel';

export interface TrainingSpec { request: Record<string, unknown>; name: string; task: 'classification' | 'regression'; summary: string }

async function follow(task: NotebookTask, signal: AbortSignal, onUpdate: (task: NotebookTask) => void): Promise<NotebookTask> {
  let current = task;
  while (!taskDone(current)) {
    await pause(600, signal);
    current = await api<NotebookTask>(`v1/notebooks/tasks/${current.id}`, { signal });
    onUpdate(current);
  }
  return current;
}

function Markdown({ source }: { source: string }) {
  const blocks = useMemo(() => parseMarkdown(source), [source]);
  const inline = (text: string) => inlineMarks(text).map((part, index) => part.mark === 'code' ? <code key={index}>{part.text}</code> : part.mark === 'bold' ? <strong key={index}>{part.text}</strong> : <span key={index}>{part.text}</span>);
  if (!blocks.length) return <p className="fineprint">Empty markdown cell. Double-click to edit.</p>;
  return <div className="nb-markdown">{blocks.map((block, index) => block.kind === 'heading'
    ? (block.level <= 1 ? <h3 key={index}>{inline(block.text)}</h3> : <h4 key={index}>{inline(block.text)}</h4>)
    : block.kind === 'list' ? <ul key={index}>{block.items.map((item, i) => <li key={i}>{inline(item)}</li>)}</ul>
    : block.kind === 'code' ? <pre key={index}>{block.text}</pre> : <p key={index}>{inline(block.text)}</p>)}</div>;
}

function OutputView({ output }: { output: Output }) {
  if (output.output_type === 'stream') return <pre className={`nb-stream ${output.name === 'stderr' ? 'stderr' : ''}`}>{output.text}</pre>;
  if (output.output_type === 'error') return <pre className="nb-error">{stripAnsi(output.traceback.length ? output.traceback.join('\n') : `${output.ename}: ${output.evalue}`)}</pre>;
  const data = output.data;
  if (typeof data['image/png'] === 'string') return <img className="nb-image" alt="Cell output" src={`data:image/png;base64,${String(data['image/png']).replace(/\n/g, '')}`} />;
  if (typeof data['image/jpeg'] === 'string') return <img className="nb-image" alt="Cell output" src={`data:image/jpeg;base64,${String(data['image/jpeg']).replace(/\n/g, '')}`} />;
  if (typeof data['image/svg+xml'] === 'string') return <img className="nb-image" alt="Cell output" src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(String(data['image/svg+xml']))}`} />;
  // HTML (DataFrames, reports) renders in a sandbox with scripts disabled; same-origin only so the frame can be sized to its content.
  if (typeof data['text/html'] === 'string') return <iframe className="nb-html" title="Cell output" sandbox="allow-same-origin"
    srcDoc={`<!doctype html><style>html{color-scheme:light}body{font:12px system-ui,sans-serif;margin:6px;color:#1d2330;background:#fff}table{border-collapse:collapse}td,th{border-bottom:1px solid #e3e6ec;padding:3px 9px;text-align:right}th{color:#4a5263}tr:nth-child(even) td{background:#f6f7f9}</style>${data['text/html']}`}
    onLoad={event => { const frame = event.currentTarget; const height = frame.contentDocument?.documentElement.scrollHeight; if (height) frame.style.height = `${Math.min(height + 4, 480)}px`; }} />;
  if (typeof data['text/markdown'] === 'string') return <Markdown source={String(data['text/markdown'])} />;
  return <pre className="nb-stream">{String(data['text/plain'] ?? '')}</pre>;
}

function RuntimeForm({ catalog, onAdded, onCancel }: { catalog: NotebookCatalog; onAdded: (runtime: Runtime) => void; onCancel: () => void }) {
  const remote = catalog.providers.filter(item => item.kind !== 'local');
  const [kind, setKind] = useState<RuntimeKind>('colab');
  const [values, setValues] = useState({ name: '', url: '', username: '', token: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const provider = remote.find(item => item.kind === kind) ?? remote[0];

  async function save() {
    setBusy(true); setError('');
    try { onAdded(await api<Runtime>('v1/notebooks/runtimes', { method: 'POST', body: JSON.stringify({ kind, ...values }) })); }
    catch (failure) { setError(errorMessage(failure, 'Could not connect to that runtime.')); }
    finally { setBusy(false); }
  }

  return <div className="nb-runtime-form" role="group" aria-label="Add a GPU runtime">
    <label>Provider<select value={kind} onChange={event => setKind(event.target.value as RuntimeKind)}>{remote.map(item => <option key={item.kind} value={item.kind}>{item.label}</option>)}</select></label>
    <p className="fineprint">{provider.help}</p>
    {provider.setup && <div className="nb-setup">
      <div className="button-row"><strong>Setup cell</strong><button type="button" className="text-button" onClick={() => { void navigator.clipboard?.writeText(provider.setup!).then(() => setCopied(true)); }}>{copied ? 'Copied' : 'Copy'}</button></div>
      <pre>{provider.setup}</pre>
    </div>}
    <div className="field-pair">
      <label>Name <span>optional</span><input value={values.name} maxLength={60} placeholder={provider.label.split(' (')[0]} onChange={event => setValues({ ...values, name: event.target.value })} /></label>
      <label>{kind === 'jupyterhub' ? 'Hub URL' : 'Server URL'}<input value={values.url} placeholder={kind === 'colab' ? 'https://….trycloudflare.com' : 'https://…'} onChange={event => setValues({ ...values, url: event.target.value })} /></label>
      {provider.fields.includes('username') && <label>User name<input value={values.username} autoComplete="username" onChange={event => setValues({ ...values, username: event.target.value })} /></label>}
      <label>{kind === 'jupyterhub' ? 'API token' : 'Token'}<input type="password" value={values.token} autoComplete="off" onChange={event => setValues({ ...values, token: event.target.value })} /></label>
    </div>
    <p className="fineprint">The token is tested, then stored encrypted on the QuanTerm server. It is never shown again or sent to your browser.</p>
    {error && <p className="fineprint bad" role="alert">{error}</p>}
    <div className="button-row">
      <button type="button" className="primary" disabled={busy || !values.url || !values.token || (kind === 'jupyterhub' && !values.username)} onClick={() => void save()}>{busy ? 'Testing connection…' : 'Test & save runtime'}</button>
      <button type="button" className="text-button" onClick={onCancel}>Cancel</button>
    </div>
  </div>;
}

/** Notebooks in the ML lab: explore data on the local CPU server, train on a remote GPU runtime, and import the model back into the registry. */
export function NotebookLab({ training, onImported }: { training: TrainingSpec | null; onImported: (modelId: string) => void }) {
  const [catalog, setCatalog] = useState<NotebookCatalog | null>(null);
  const [runtimes, setRuntimes] = useState<Runtime[]>([]);
  const [list, setList] = useState<NotebookSummary[]>([]);
  const [notebook, setNotebook] = useState<Notebook | null>(null);
  const [cells, setCells] = useState<Cell[]>([]);
  const [dirty, setDirty] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [run, setRun] = useState<NotebookTask | null>(null);
  const [adding, setAdding] = useState(false);
  const [connecting, setConnecting] = useState('');
  const [dataTask, setDataTask] = useState<NotebookTask | null>(null);
  const [sets, setSets] = useState<RuntimeFile[]>([]);
  const [chosenSet, setChosenSet] = useState('');
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  const runtime = runtimes.find(item => item.id === notebook?.runtime_id) ?? runtimes[0];
  const running = !!run && !taskDone(run);
  const states = useMemo(() => Object.fromEntries((run?.cells ?? []).map(cell => [cell.id, cell])) as Record<string, CellRun>, [run]);

  const loadRuntimes = useCallback(async () => setRuntimes((await api<{ runtimes: Runtime[] }>('v1/notebooks/runtimes')).runtimes), []);
  const loadList = useCallback(async () => {
    const found = (await api<{ notebooks: NotebookSummary[] }>('v1/notebooks')).notebooks;
    setList(found);
    return found;
  }, []);

  const open = useCallback(async (id: string) => {
    const found = await api<Notebook>(`v1/notebooks/${id}`);
    setNotebook(found); setCells(found.cells); setDirty(false); setRun(null); setEditing(null);
  }, []);

  useEffect(() => {
    const controller = new AbortController(); abort.current = controller;
    (async () => {
      setCatalog(await api<NotebookCatalog>('v1/notebooks/catalog'));
      await loadRuntimes();
      const found = await loadList();
      if (found.length) await open(found[0].id);
      else await open((await api<Notebook>('v1/notebooks', { method: 'POST', body: JSON.stringify({ name: 'Exploration' }) })).id).then(loadList);
    })().catch(failure => setError(errorMessage(failure, 'Notebooks are unavailable.')));
    return () => controller.abort();
  }, [loadRuntimes, loadList, open]);

  const loadSets = useCallback(async (runtimeId: string) => {
    try {
      const found = (await api<{ files: RuntimeFile[] }>(`v1/notebooks/runtimes/${runtimeId}/files`)).files.filter(item => item.type === 'directory');
      setSets(found); setChosenSet(current => found.some(item => item.name === current) ? current : found[0]?.name ?? '');
    } catch { setSets([]); }
  }, []);
  useEffect(() => { if (runtime?.connected) void loadSets(runtime.id); }, [runtime?.id, runtime?.connected, loadSets]);

  const save = useCallback(async (next: Partial<{ name: string; runtime_id: string; cells: Cell[] }> = {}) => {
    if (!notebook) return null;
    const payload = { name: next.name ?? notebook.name, runtime_id: next.runtime_id ?? notebook.runtime_id, cells: savePayload(next.cells ?? cells) };
    const saved = await api<Notebook>(`v1/notebooks/${notebook.id}`, { method: 'PUT', body: JSON.stringify(payload) });
    setNotebook(saved); setDirty(false);
    return saved;
  }, [notebook, cells]);

  useEffect(() => {
    if (!dirty || running) return;
    const timer = setTimeout(() => { void save().then(() => loadList()).catch(failure => setError(errorMessage(failure, 'Could not save the notebook.'))); }, 1200);
    return () => clearTimeout(timer);
  }, [dirty, running, save, loadList]);

  function edit(id: string, change: Partial<Cell>) { setCells(current => current.map(cell => cell.id === id ? { ...cell, ...change } : cell)); setDirty(true); }
  function insert(after: number, type: Cell['type'] = 'code', source = '') { const cell = newCell(type, source); setCells(current => [...current.slice(0, after + 1), cell, ...current.slice(after + 1)]); setEditing(cell.id); setDirty(true); return cell; }
  function move(index: number, by: number) { setCells(current => { const next = [...current]; const [cell] = next.splice(index, 1); next.splice(Math.max(0, Math.min(next.length, index + by)), 0, cell); return next; }); setDirty(true); }
  function remove(id: string) { setCells(current => current.filter(cell => cell.id !== id)); setDirty(true); }

  async function runtimeAction(action: 'connect' | 'disconnect' | 'interrupt' | 'restart', target = runtime) {
    if (!target) return;
    setConnecting(action); setError('');
    try {
      await api(`v1/notebooks/runtimes/${target.id}/${action}`, { method: 'POST', body: '{}' });
      await loadRuntimes();
      if (action === 'connect' || action === 'restart') await loadSets(target.id);
    } catch (failure) { setError(errorMessage(failure, `Could not ${action} the runtime.`)); }
    finally { setConnecting(''); }
  }

  async function execute(targets: Cell[]) {
    const code = targets.filter(cell => cell.type === 'code' && cell.source.trim());
    if (!notebook || !code.length || running) return;
    setError('');
    try {
      await save();
      const controller = abort.current!;
      const started = await api<NotebookTask>(`v1/notebooks/${notebook.id}/run`, { method: 'POST', body: JSON.stringify({ cells: code.map(({ id, source }) => ({ id, source })) }) });
      setRun(started);
      const finished = await follow(started, controller.signal, setRun);
      const byId = Object.fromEntries((finished.cells ?? []).map(cell => [cell.id, cell]));
      setCells(current => current.map(cell => byId[cell.id] && byId[cell.id].status !== 'skipped' && byId[cell.id].status !== 'queued' ? { ...cell, outputs: byId[cell.id].outputs, execution_count: byId[cell.id].execution_count } : cell));
      if (finished.error) setError(finished.error);
      void loadRuntimes();
    } catch (failure) { if ((failure as Error).name !== 'AbortError') setError(errorMessage(failure, 'The run failed.')); }
  }

  async function sendTrainingSet() {
    if (!runtime || !training) return;
    setError('');
    try {
      const started = await api<NotebookTask>(`v1/notebooks/runtimes/${runtime.id}/training-set`, { method: 'POST', body: JSON.stringify({ ...training.request, set: slug(training.name) }) });
      setDataTask(started);
      const finished = await follow(started, abort.current!.signal, setDataTask);
      if (finished.status === 'succeeded') {
        await loadSets(runtime.id); setChosenSet(finished.set ?? '');
        if (!cells.some(cell => cell.source.includes(`qt.load(${JSON.stringify(finished.set)})`))) insert(cells.length - 1, 'code', trainingSnippet(finished.set!, training.task));
      }
    } catch (failure) { if ((failure as Error).name !== 'AbortError') setError(errorMessage(failure)); }
  }

  async function importModel() {
    if (!runtime || !chosenSet) return;
    setError('');
    try {
      const started = await api<NotebookTask>(`v1/notebooks/runtimes/${runtime.id}/import-model`, { method: 'POST', body: JSON.stringify({ set: chosenSet }) });
      setDataTask(started);
      const finished = await follow(started, abort.current!.signal, setDataTask);
      if (finished.status === 'succeeded' && finished.model_id) onImported(finished.model_id);
    } catch (failure) { if ((failure as Error).name !== 'AbortError') setError(errorMessage(failure)); }
  }

  async function createNotebook(ipynb?: unknown, name?: string) {
    try {
      const created = await api<Notebook>('v1/notebooks', { method: 'POST', body: JSON.stringify({ name: name ?? 'Untitled notebook', runtime_id: runtime?.id ?? 'local', ...(ipynb ? { ipynb } : {}) }) });
      await loadList(); await open(created.id);
    } catch (failure) { setError(errorMessage(failure, 'Could not create the notebook.')); }
  }

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      // The proxy takes requests up to 1 MB: large notebooks come in without their saved outputs.
      if (file.size > 900_000 && Array.isArray(parsed.cells)) parsed.cells = parsed.cells.map((cell: Record<string, unknown>) => ({ ...cell, outputs: [] }));
      await createNotebook(parsed, file.name.replace(/\.ipynb$/i, ''));
    } catch (failure) { setError(errorMessage(failure, 'That file is not a Jupyter notebook.')); }
  }

  function keys(event: KeyboardEvent<HTMLTextAreaElement>, index: number) {
    if (event.key === 'Enter' && (event.shiftKey || event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      void execute([cells[index]]);
      if (event.shiftKey) { const next = cells[index + 1]; if (next) setEditing(next.id); else insert(index); }
    }
  }

  if (!catalog || !notebook) return error ? <ErrorBanner>{error}</ErrorBanner> : <p className="fineprint">Loading notebooks…</p>;
  const remote = runtime && runtime.kind !== 'local';
  return <div className="nb-lab">
    {error && <ErrorBanner title="Notebook" onDismiss={() => setError('')}>{error}</ErrorBanner>}

    <Panel title="Runtime" subtitle={runtime?.kind === 'local' ? 'Light exploratory analysis on this computer' : 'Remote compute for heavy training'}
      actions={<button type="button" className="secondary" onClick={() => setAdding(!adding)}>{adding ? 'Close' : 'Add GPU runtime'}</button>}>
      <div className="form-body">
        <div className="nb-runtime-bar">
          <label>Run cells on<select aria-label="Runtime" value={runtime?.id ?? 'local'} disabled={running} onChange={event => { void save({ runtime_id: event.target.value }).then(() => loadList()); }}>
            {runtimes.map(item => <option key={item.id} value={item.id}>{item.name}{item.kind !== 'local' ? ` · ${item.url?.replace(/^https?:\/\//, '').slice(0, 40)}` : ''}</option>)}
          </select></label>
          <span className={`nb-status ${runtime?.connected ? 'on' : ''}`} role="status">{connecting ? `${connecting[0].toUpperCase()}${connecting.slice(1)}ing…` : runtime?.connected ? hardware(runtime) || 'Connected' : 'Not connected'}</span>
          <div className="button-row">
            {runtime?.connected ? <>
              <button type="button" className="secondary" disabled={!!connecting} onClick={() => void runtimeAction('interrupt')}>Interrupt</button>
              <button type="button" className="secondary" disabled={!!connecting || running} onClick={() => void runtimeAction('restart')}>Restart</button>
              <button type="button" className="text-button" disabled={!!connecting || running} onClick={() => void runtimeAction('disconnect')}>Disconnect</button>
            </> : <button type="button" className="primary" disabled={!!connecting || (runtime?.kind === 'local' && !catalog.local_available)} onClick={() => void runtimeAction('connect')}>Connect</button>}
            {remote && !runtime.connected && <button type="button" className="text-button danger" onClick={() => void api(`v1/notebooks/runtimes/${runtime.id}`, { method: 'DELETE' }).then(async () => { await save({ runtime_id: 'local' }); await loadRuntimes(); }).catch(failure => setError(errorMessage(failure)))}>Remove runtime</button>}
          </div>
        </div>
        <p className="fineprint">{runtime?.kind === 'local'
          ? (catalog.local_available ? `Uses a few CPU threads, and cells stop after ${Math.round(catalog.local_timeout / 60)} minutes. Import data with quanterm.notebook.data; for training, add a GPU runtime.` : "Jupyter is not installed on the QuanTerm server: pip install '.[notebook]'.")
          : catalog.providers.find(item => item.kind === runtime?.kind)?.help}</p>
        {adding && <RuntimeForm catalog={catalog} onCancel={() => setAdding(false)} onAdded={async added => { setAdding(false); await loadRuntimes(); await save({ runtime_id: added.id }); await runtimeAction('connect', added); }} />}
      </div>
    </Panel>

    <Panel title="Training data & models" subtitle="Send the ML lab's features and labels to the runtime, train there, then bring the model back">
      <div className="form-body">
        <div className="nb-data-row">
          <div><strong>{training?.name ?? 'No training set'}</strong><p className="fineprint">{training?.summary ?? 'Pick features, a label and instruments in Train in QuanTerm first.'}</p></div>
          <button type="button" className="secondary" disabled={!training || !runtime?.connected || (!!dataTask && !taskDone(dataTask))} onClick={() => void sendTrainingSet()}
            title={!runtime?.connected ? 'Connect the runtime first' : undefined}>Send training set</button>
        </div>
        <div className="nb-data-row">
          <label>Saved model in<select aria-label="Training set with a saved model" value={chosenSet} disabled={!sets.length} onChange={event => setChosenSet(event.target.value)}>
            {sets.length ? sets.map(item => <option key={item.name} value={item.name}>{item.name}</option>) : <option value="">No training sets on this runtime</option>}
          </select></label>
          <button type="button" className="secondary" disabled={!chosenSet || !runtime?.connected || (!!dataTask && !taskDone(dataTask))} onClick={() => void importModel()}>Import model</button>
        </div>
        {dataTask && <p className={`fineprint ${dataTask.status === 'failed' ? 'bad' : ''}`} role="status">{dataTask.kind === 'training_set'
          ? (dataTask.status === 'succeeded' ? `Sent ${dataTask.rows?.toLocaleString('en-US')} rows to ${dataTask.path}/ on ${runtime?.name}. A training cell was added below.` : dataTask.status === 'failed' ? dataTask.error : 'Building features and labels…')
          : (dataTask.status === 'succeeded' ? 'Model imported into the registry with its out-of-sample diagnostics.' : dataTask.status === 'failed' ? dataTask.error : 'Importing and checking the model…')}</p>}
        <p className="fineprint">Models must follow the scikit-learn API and be saved with <code>qt.save_model(model, meta, oos=oos, folds=folds)</code>, which keeps the out-of-sample scores QuanTerm evaluates. Import loads the model file, so only import from runtimes you control.</p>
      </div>
    </Panel>

    <Panel title={<input className="nb-title" aria-label="Notebook name" value={notebook.name} maxLength={80} onChange={event => { setNotebook({ ...notebook, name: event.target.value }); setDirty(true); }} />}
      subtitle={running ? 'Running…' : dirty ? 'Unsaved changes' : `Saved ${new Date(notebook.updated_at).toLocaleTimeString()}`}
      actions={<div className="button-row">
        <select aria-label="Open notebook" value={notebook.id} onChange={event => void open(event.target.value)}>{list.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select>
        <button type="button" className="text-button" onClick={() => void createNotebook()}>New</button>
        <button type="button" className="text-button" onClick={() => fileInput.current?.click()}>Import .ipynb</button>
        <input ref={fileInput} type="file" accept=".ipynb,application/json" hidden style={{ display: 'none' }} aria-label="Notebook file" onChange={event => void importFile(event)} />
        <a className="text-link" href={`/api/v1/notebooks/${notebook.id}/ipynb`} download>Download .ipynb</a>
        <button type="button" className="text-button danger" disabled={list.length < 2} onClick={() => { if (confirm(`Delete “${notebook.name}”?`)) void api(`v1/notebooks/${notebook.id}`, { method: 'DELETE' }).then(async () => { const found = await loadList(); if (found[0]) await open(found[0].id); }); }}>Delete</button>
      </div>}>
      <div className="nb-toolbar">
        <button type="button" className="primary" disabled={running || !runtime?.connected} onClick={() => void execute(cells)} title={!runtime?.connected ? 'Connect the runtime first' : undefined}>Run all</button>
        {running && <button type="button" className="secondary" onClick={() => void runtimeAction('interrupt')}>Stop</button>}
        <button type="button" className="text-button" disabled={running} onClick={() => void api<Notebook>(`v1/notebooks/${notebook.id}`, { method: 'PUT', body: JSON.stringify({ clear_outputs: true }) }).then(found => { setNotebook(found); setCells(current => current.map(cell => ({ ...cell, outputs: [], execution_count: null }))); })}>Clear outputs</button>
        <span className="fineprint">Shift+Enter runs a cell and moves on · Ctrl/⌘+Enter runs it in place</span>
      </div>
      <ol className="nb-cells">{cells.map((cell, index) => {
        const state = states[cell.id];
        const outputs = state && state.status !== 'queued' && state.status !== 'skipped' ? state.outputs : cell.outputs;
        const count = state?.status === 'running' ? '*' : (state?.execution_count ?? cell.execution_count ?? ' ');
        return <li key={cell.id} className={`nb-cell ${cell.type} ${state ? `is-${state.status}` : ''}`} aria-label={`Cell ${index + 1}`}>
          <div className="nb-gutter">{cell.type === 'code' ? `[${count}]` : 'md'}</div>
          <div className="nb-body">
            <div className="nb-cell-actions">
              {cell.type === 'code' && <button type="button" className="text-button" aria-label={`Run cell ${index + 1}`} disabled={running || !runtime?.connected} onClick={() => void execute([cell])}>Run</button>}
              <select aria-label={`Cell ${index + 1} type`} value={cell.type} disabled={running} onChange={event => edit(cell.id, { type: event.target.value as Cell['type'], outputs: [] })}><option value="code">Code</option><option value="markdown">Markdown</option></select>
              <button type="button" className="text-button" aria-label={`Move cell ${index + 1} up`} disabled={!index || running} onClick={() => move(index, -1)}>↑</button>
              <button type="button" className="text-button" aria-label={`Move cell ${index + 1} down`} disabled={index === cells.length - 1 || running} onClick={() => move(index, 1)}>↓</button>
              <button type="button" className="text-button danger" aria-label={`Delete cell ${index + 1}`} disabled={running || cells.length < 2} onClick={() => remove(cell.id)}>Delete</button>
            </div>
            {cell.type === 'markdown' && editing !== cell.id
              ? <div className="nb-md-view" onDoubleClick={() => setEditing(cell.id)}><Markdown source={cell.source} /></div>
              : <textarea aria-label={`Cell ${index + 1} source`} className="nb-source" spellCheck={false} value={cell.source} rows={Math.min(30, Math.max(2, cell.source.split('\n').length))}
                  autoFocus={editing === cell.id} onFocus={() => setEditing(cell.id)} onBlur={() => cell.type === 'markdown' && setEditing(null)}
                  onChange={event => edit(cell.id, { source: event.target.value })} onKeyDown={event => keys(event, index)} />}
            {cell.type === 'code' && outputs.length > 0 && <div className="nb-outputs" aria-label={`Cell ${index + 1} output`}>{outputs.map((output, i) => <OutputView key={i} output={output} />)}</div>}
            <div className="nb-insert"><button type="button" className="text-button" onClick={() => insert(index)}>+ Code</button><button type="button" className="text-button" onClick={() => insert(index, 'markdown')}>+ Markdown</button></div>
          </div>
        </li>;
      })}</ol>
    </Panel>
  </div>;
}
