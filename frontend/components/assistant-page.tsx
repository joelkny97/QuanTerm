"use client";

import { FormEvent, useEffect, useRef, useState, type ReactNode } from 'react';
import { api, pause } from '../lib/api';
import { errorMessage } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { parseRef, type AnalysisTask, type LlmStatus } from '../lib/llm';
import { AnalysisTurn, RefPicker, type AttachedRef } from './assistant-analysis';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Icon } from './shell/icons';

type Turn = { role: 'user'; content: string; refs: AttachedRef[] } | { role: 'assistant'; task: AnalysisTask };

const EXAMPLES = ["What's AAPL's P/E and net margin?", 'Why did NVDA move over the last month?', 'Compare MSFT, GOOGL and AMZN', 'Analyze the financials of $COST',
  'What is the CAGR from 120 to 310 over 6 years?'];

/** The assistant: every message runs QuanTerm's guarded flow (services/api/llm.py → quanterm/llm/reasoning.py), from quick answers to step-by-step analyses. */
export function AssistantPage() {
  const [symbol, setSymbol] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState('');
  const [refs, setRefs] = useState<AttachedRef[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState<LlmStatus | null>(null);
  const [ingesting, setIngesting] = useState('');
  const endRef = useRef<HTMLDivElement>(null);
  const abort = useRef<AbortController | null>(null);

  const [checking, setChecking] = useState(false);
  function loadStatus() {
    setChecking(true);
    api<LlmStatus>('v1/llm/status').then(setStatus).catch(() => setStatus(null)).finally(() => setChecking(false));
  }
  useEffect(() => {
    loadStatus();
    const params = new URLSearchParams(window.location.search);
    const requested = params.get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
    const ref = parseRef(params.get('ref') ?? '');
    if (ref) setRefs([ref]);
    return () => abort.current?.abort();
  }, []);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [turns.length, busy]);

  async function ask(text: string) {
    const question = text.trim() || (refs.length ? 'Is this any good, and what could make the result misleading?' : '');
    if (!question || busy) return;
    const attached = refs;
    setTurns(current => [...current, { role: 'user', content: question, refs: attached }]);
    setInput(''); setRefs([]); setBusy(true); setError('');
    const controller = new AbortController(); abort.current = controller;
    const show = (task: AnalysisTask) => setTurns(current => {
      const index = current.findIndex(turn => turn.role === 'assistant' && turn.task.id === task.id);
      return index < 0 ? [...current, { role: 'assistant', task }] : current.map((turn, i) => i === index ? { role: 'assistant', task } : turn);
    });
    try {
      let task = await api<AnalysisTask>('v1/llm/analyze', { method: 'POST', signal: controller.signal,
        body: JSON.stringify({ question, symbol: symbol || undefined, refs: attached.map(({ kind, id }) => ({ kind, id })) }) });
      show(task);
      while (task.status === 'running') {
        await pause(700, controller.signal);
        task = await api<AnalysisTask>(`v1/llm/analyses/${task.id}`, { signal: controller.signal });
        show(task);
      }
      if (task.error) setError(task.error);
    } catch (failure) {
      if ((failure as Error).name !== 'AbortError') setError(errorMessage(failure, 'The assistant is unavailable. Check the LLM endpoint in Settings.'));
    } finally { setBusy(false); }
  }

  async function ingest() {
    setIngesting('Starting…'); setError('');
    try {
      const job = await api<{ id: string }>('v1/llm/ingest', { method: 'POST', body: JSON.stringify(symbol ? { symbols: [symbol] } : {}) });
      for (let attempt = 0; attempt < 400; attempt += 1) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const state = await api<{ status: string; error: string | null; stage?: string; result?: { embedded?: number; total?: number } }>(`v1/llm/jobs/${job.id}`);
        if (state.status === 'succeeded') { setIngesting(`Embedded ${state.result?.embedded ?? 0} items (${state.result?.total ?? 0} total).`); loadStatus(); return; }
        if (state.status === 'failed' || state.status === 'cancelled') throw new Error(state.error ?? 'ingest failed');
        setIngesting(state.stage ? `Ingesting · ${state.stage}` : 'Ingesting…');
      }
      setIngesting('Still running; check back shortly.');
    } catch (failure) { setError(errorMessage(failure, 'Ingest failed.')); setIngesting(''); }
  }

  const ready = status?.reachable && status?.chat_ready;
  const doneIngesting = ingesting.includes('Embedded') || ingesting.includes('check');
  return <div className="assistant-page">
    <div className="assistant-bar">
      <div className="assistant-title"><h1>Assistant</h1><span>Financial research over QuanTerm&apos;s data, with every figure checked</span></div>
      <AssistantSettings status={status} checking={checking} onRecheck={loadStatus}>
        <div className="assistant-index">
          <div><span className="section-label">Search index</span>
            <strong>{status ? `${status.vectors.toLocaleString()} document${status.vectors === 1 ? '' : 's'}` : '—'}</strong>
            <small>{status?.vectors ? 'news embedded for retrieval' : 'nothing embedded yet; ingest news to search it'}</small></div>
          <button type="button" className="secondary" disabled={(!!ingesting && !doneIngesting) || !status?.embed_ready} onClick={() => void ingest()}>
            {ingesting && !doneIngesting ? ingesting : symbol ? `Ingest ${symbol} news` : 'Ingest stored news'}
          </button>
          {ingesting && doneIngesting && <p className="fineprint">{ingesting}</p>}
        </div>
        <p className="assistant-guardrails" aria-label="Guardrails">Guardrails: financial research only, anything else is declined. Numbers come from QuanTerm&apos;s data and
          calculator, never from the model; every figure in an answer is checked and unverified ones are removed. Not investment advice.</p>
      </AssistantSettings>
    </div>
    <div className="results-column">
      {error && <ErrorBanner title="Assistant" onDismiss={() => setError('')}>{error}</ErrorBanner>}
      {status && !ready && <ErrorBanner title="Assistant not ready">{status.error ? status.error : status.provider === 'anthropic' ? 'Set ANTHROPIC_API_KEY in the API environment (or run `ant auth login`) and restart the API.' : !status.reachable ? `Cannot reach ${status.base_url}. Set OLLAMA_BASE_URL (and OLLAMA_API_KEY) and restart the API.` : `Pull the chat model on the endpoint: ollama pull ${status.chat_model}.`}</ErrorBanner>}
      {turns.length === 0
        ? <EmptyState title="Ask about a ticker, a company or your saved research.">
            Quick questions get a direct answer; "why", "analyze" and "review" questions are worked through step by step, and every figure is checked against QuanTerm&apos;s data.
            <span className="chips assistant-examples">{EXAMPLES.map(example => <button key={example} type="button" className="chip-button" onClick={() => void ask(example)}>{example}</button>)}</span>
          </EmptyState>
        : <div className="assistant-thread">
          {turns.map((turn, index) => turn.role === 'user'
            ? <div key={index} className="assistant-turn user"><span className="section-label">You{turn.refs.length ? ` · ${turn.refs.map(ref => ref.title ?? `${ref.kind ?? 'saved'}:${ref.id.slice(0, 8)}`).join(', ')}` : ''}</span><p className="assistant-text">{turn.content}</p></div>
            : <AnalysisTurn key={turn.task.id} task={turn.task} />)}
          <div ref={endRef} />
        </div>}
      <form className="assistant-composer" onSubmit={(event: FormEvent) => { event.preventDefault(); void ask(input); }}>
        <RefPicker refs={refs} onChange={setRefs} disabled={busy} />
        <div className="assistant-input">
          <input className="assistant-focus" aria-label="Focus ticker (optional)" title="Focus ticker (optional)" value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} placeholder="Ticker"
            disabled={busy} onChange={event => setSymbol(event.target.value.toUpperCase())} />
          <input aria-label="Message" value={input} maxLength={2000} disabled={busy} placeholder={ready ? (refs.length ? 'Ask about the attached work…' : 'Ask a question…') : 'Configure the LLM endpoint to start'} onChange={event => setInput(event.target.value)} />
          <button className="primary" type="submit" disabled={busy || (!input.trim() && !refs.length)}>{busy ? 'Working…' : 'Send'}</button>
        </div>
      </form>
    </div>
  </div>;
}

type Health = 'ok' | 'bad' | 'idle';

/** The LLM configuration as a list: provider, endpoint and models in full (they wrap instead of truncating), each with its state. */
/** Gear button at the right of the bar; the configuration, index and guardrails live in its popover. */
function AssistantSettings({ status, checking, onRecheck, children }: { status: LlmStatus | null; checking: boolean; onRecheck: () => void; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close); document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);
  const ready = !!(status?.reachable && status?.chat_ready);
  const state = !status ? (checking ? 'Checking…' : 'Unknown') : ready ? 'Ready' : status.reachable ? 'Setup needed' : 'Offline';
  return <div className="assistant-settings" ref={box}>
    <span className={`assistant-state ${status ? (ready ? 'ok' : 'bad') : ''}`} title={state}><i aria-hidden="true" />{state}</span>
    <button type="button" className="icon-button" aria-label="Assistant settings" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="settings" /></button>
    {open && <div className="assistant-settings-panel" role="dialog" aria-label="Assistant settings">
      <AssistantConfig status={status} checking={checking} onRecheck={onRecheck} />
      {children}
    </div>}
  </div>;
}

function AssistantConfig({ status, checking, onRecheck }: { status: LlmStatus | null; checking: boolean; onRecheck: () => void }) {
  const claude = status?.provider === 'anthropic';
  const ready = !!(status?.reachable && status?.chat_ready);
  const overall = !status ? { text: checking ? 'Checking…' : 'Unknown', tone: '' } : ready ? { text: 'Ready', tone: 'ok' } : { text: status.reachable ? 'Setup needed' : 'Offline', tone: 'bad' };
  const rows: { label: string; value: string; detail: string; health: Health }[] = status ? [
    { label: 'Provider', value: claude ? 'Claude · Anthropic API' : 'Ollama', detail: claude ? (status.authenticated ? 'API key set' : 'no API key') : (status.reachable ? 'endpoint reachable' : 'endpoint unreachable'), health: status.reachable ? 'ok' : 'bad' },
    ...(claude ? [] : [{ label: 'Endpoint', value: status.base_url || '—', detail: status.reachable ? 'OLLAMA_BASE_URL' : 'cannot connect; check OLLAMA_BASE_URL', health: (status.reachable ? 'ok' : 'bad') as Health }]),
    { label: 'Chat model', value: status.chat_model || '—', detail: status.chat_ready ? 'ready' : claude ? 'needs an API key' : `not pulled: ollama pull ${status.chat_model}`, health: status.chat_ready ? 'ok' : 'bad' },
    { label: 'Embeddings', value: status.embed_model || '—', detail: status.embed_ready ? `${status.embed_provider} · ${status.embed_dim}-dim` : 'unavailable; retrieval is off', health: status.embed_ready ? 'ok' : 'idle' },
  ] : [];
  return <section className="assistant-config" aria-label="Assistant configuration">
    <div className="assistant-config-head">
      <span className={`status-pill ${overall.tone}`}>{overall.text}</span>
      <button type="button" className="text-button" disabled={checking} onClick={onRecheck}>{checking ? 'Checking…' : '↻ Recheck'}</button>
    </div>
    {rows.length > 0 ? <dl>{rows.map(row => <div key={row.label} className={`config-row ${row.health}`}>
      <dt><i aria-hidden="true" />{row.label}</dt>
      <dd><code title={row.value}>{row.value}</code><small>{row.detail}</small></dd>
    </div>)}</dl> : <p className="fineprint">{checking ? 'Asking the API for the assistant configuration…' : 'Could not load the assistant configuration from the API.'}</p>}
    {!claude && status && status.models.length > 0 && <details className="config-models">
      <summary>{status.models.length} model{status.models.length === 1 ? '' : 's'} on the endpoint</summary>
      <ul>{status.models.map(model => <li key={model} className={model === status.chat_model || model.startsWith(`${status.chat_model}:`) ? 'active' : ''}><code>{model}</code></li>)}</ul>
    </details>}
    <p className="fineprint">Change the provider and models in the API environment (<code>QUANTERM_LLM_PROVIDER</code>, <code>QUANTERM_LLM_MODEL</code>, <code>QUANTERM_EMBED_MODEL</code>); see docs/assistant.md.</p>
  </section>;
}
