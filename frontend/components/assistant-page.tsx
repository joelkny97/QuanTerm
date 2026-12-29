"use client";

import { FormEvent, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { parseRef, type Ask, type LlmStatus, type StreamEvent, type Thread, type ThreadDetail, type ThreadTurn } from '../lib/llm';
import { streamTurn } from '../lib/llm-stream';
import { AnalysisTurn, RefPicker, type AttachedRef } from './assistant-analysis';
import { AgentModePicker, AGENT_MODES, type AgentMode } from './agent-mode-picker';
import { AutoQuantSection } from './autoquant-panel';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Icon } from './shell/icons';

const EXAMPLES = ["What's AAPL's P/E and net margin?", 'Why did NVDA move over the last month?', 'Compare MSFT, GOOGL and AMZN', 'Analyze the financials of $COST',
  'What is the CAGR from 120 to 310 over 6 years?'];

const MODE_KEY = 'qt-assistant-mode';

const blankTurn =(id: string, question: string, refs: AttachedRef[]): ThreadTurn => ({
  id, status: 'running', question, intent: null, mode: null, symbol: null, symbols: [], refs: refs.map(ref => ({ kind: ref.kind ?? 'result', id: ref.id, title: ref.title ?? '' })),
  trace: [], plan: [], notes: [], answer: null, issues: [], facts: {}, sources: [], errors: {}, guard: {}, error: null });

/** Folds one streamed event into the turn it belongs to. */
function applyEvent(turns: ThreadTurn[], id: string, event: StreamEvent): ThreadTurn[] {
  const data = event.data as Record<string, unknown>;
  return turns.map(turn => {
    if (turn.id !== id) return turn;
    switch (event.event) {
      case 'turn': return { ...turn, id: String(data.turn_id) };
      case 'step': return { ...turn, trace: [...turn.trace, data as unknown as ThreadTurn['trace'][number]] };
      case 'plan': return { ...turn, plan: (data.steps as ThreadTurn['plan']) ?? [], specialists: (data.specialists as string[]) ?? [] };
      case 'interrupt': return { ...turn, status: 'waiting', interrupt: data as unknown as Ask };
      case 'final': return { ...(data as unknown as ThreadTurn), id: String(data.turn_id ?? turn.id), status: 'succeeded', interrupt: null };
      case 'error': return { ...turn, status: 'failed', error: String(data.error ?? 'The assistant failed.') };
      default: return turn;
    }
  });
}

/** The assistant: conversations with QuanTerm's orchestrated analysts, streamed live, every figure cited and checked. */
export function AssistantPage() {
  const [symbol, setSymbol] = useState('');
  const [threads, setThreads] = useState<Thread[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ThreadTurn[]>([]);
  const [input, setInput] = useState('');
  const [refs, setRefs] = useState<AttachedRef[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [status, setStatus] = useState<LlmStatus | null>(null);
  const [ingesting, setIngesting] = useState('');
  const [checking, setChecking] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [mode, setMode] = useState<AgentMode>('assistant');
  const endRef = useRef<HTMLDivElement>(null);
  const abort = useRef<AbortController | null>(null);
  const live = useRef('');

  function loadStatus() {
    setChecking(true);
    api<LlmStatus>('v1/llm/status').then(setStatus).catch(() => setStatus(null)).finally(() => setChecking(false));
  }
  const loadThreads = useCallback(() => api<{ threads: Thread[] }>('v1/llm/threads').then(found => setThreads(found.threads)).catch(() => undefined), []);

  const openThread = useCallback(async (id: string | null) => {
    abort.current?.abort();
    setError(''); setNotice(''); setListOpen(false); setThreadId(id);
    try { window.history.replaceState(null, '', id ? `?thread=${id}` : window.location.pathname); } catch { /* cosmetic */ }
    if (!id) { setTurns([]); return; }
    try {
      const found = await api<ThreadDetail>(`v1/llm/threads/${id}`);
      setTurns(found.turns);
      if (found.busy) setNotice('This conversation is still answering elsewhere; reopen it in a moment to see the reply.');
    } catch (failure) { setError(errorMessage(failure)); setTurns([]); }
  }, []);

  useEffect(() => {
    loadStatus();
    void loadThreads();
    const params = new URLSearchParams(window.location.search);
    const requested = params.get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
    const ref = parseRef(params.get('ref') ?? '');
    if (ref) setRefs([ref]);
    const thread = params.get('thread');
    if (thread && /^[a-f0-9]{32}$/.test(thread)) void openThread(thread);
    // ?mode=workflow (or the older ?autoquant=1) opens the workflow; a conversation link opens the chat; otherwise the browser remembers.
    let saved: string | null = null;
    try { saved = localStorage.getItem(MODE_KEY); } catch { /* preference is optional */ }
    if (params.get('mode') === 'workflow' || params.get('autoquant') === '1' || (!thread && params.get('mode') !== 'assistant' && saved === 'workflow')) setMode('workflow');
    return () => abort.current?.abort();
  }, [loadThreads, openThread]);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [turns.length, busy]);

  async function run(path: string, body: unknown, id: string) {
    const controller = new AbortController(); abort.current = controller;
    live.current = id;
    setBusy(true); setError('');
    try {
      await streamTurn(path, body, event => {
        const current = live.current;
        if (event.event === 'turn') live.current = String((event.data as { turn_id: string }).turn_id);
        if (event.event === 'error') setError(String((event.data as { error?: string }).error ?? 'The assistant failed.'));
        setTurns(previous => applyEvent(previous, current, event));
      }, controller.signal);
    } catch (failure) {
      if ((failure as Error).name !== 'AbortError') {
        setError(errorMessage(failure, 'The assistant is unavailable. Check the configuration under the settings gear.'));
        setTurns(previous => previous.map(turn => turn.id === live.current && turn.status === 'running' ? { ...turn, status: 'failed' } : turn));
      }
    } finally { setBusy(false); void loadThreads(); }
  }

  async function ask(text: string) {
    const question = text.trim() || (refs.length ? 'Is this any good, and what could make the result misleading?' : '');
    if (!question || busy) return;
    const attached = refs;
    let id = threadId;
    if (!id) {
      try {
        const created = await api<Thread>('v1/llm/threads', { method: 'POST', body: '{}' });
        id = created.id; setThreadId(id); setThreads(previous => [created, ...previous]);
        try { window.history.replaceState(null, '', `?thread=${id}`); } catch { /* cosmetic */ }
      } catch (failure) { setError(errorMessage(failure)); return; }
    }
    const placeholder = `pending-${Date.now()}`;
    setTurns(previous => [...previous, blankTurn(placeholder, question, attached)]);
    setInput(''); setRefs([]);
    await run(`v1/llm/threads/${id}/messages`, { question, symbol: symbol || undefined, refs: attached.map(({ kind, id: ref }) => ({ kind, id: ref })) }, placeholder);
  }

  async function answer(turn: ThreadTurn, value: string) {
    if (!threadId || busy) return;
    setTurns(previous => previous.map(item => item.id === turn.id ? { ...item, status: 'running', interrupt: null, trace: [] } : item));
    await run(`v1/llm/threads/${threadId}/resume`, { value: { symbol: value } }, turn.id);
  }

  async function rename(thread: Thread) {
    const title = window.prompt('Rename conversation', thread.title)?.trim();
    if (!title) return;
    try { await api(`v1/llm/threads/${thread.id}`, { method: 'PATCH', body: JSON.stringify({ title }) }); void loadThreads(); }
    catch (failure) { setError(errorMessage(failure)); }
  }

  async function remove(thread: Thread) {
    if (!window.confirm(`Delete "${thread.title}" and its answers?`)) return;
    try {
      await api(`v1/llm/threads/${thread.id}`, { method: 'DELETE' });
      if (thread.id === threadId) void openThread(null);
      void loadThreads();
    } catch (failure) { setError(errorMessage(failure)); }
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
  const waiting = turns.some(turn => turn.status === 'waiting');
  const title = threads.find(thread => thread.id === threadId)?.title;
  const workflow = mode === 'workflow';
  function switchMode(next: AgentMode) {
    setMode(next); setListOpen(false);
    try { localStorage.setItem(MODE_KEY, next); } catch { /* preference is optional */ }
    try { window.history.replaceState(null, '', next === 'workflow' ? '?mode=workflow' : threadId ? `?thread=${threadId}` : window.location.pathname); } catch { /* cosmetic */ }
  }
  return <div className="assistant-page">
    <div className="assistant-bar">
      <AgentModePicker mode={mode} onChange={switchMode} disabled={busy} />
      <div className="assistant-title"><h1 className="visually-hidden">{workflow ? 'AutoQuant' : 'Assistant'}</h1>
        <span>{workflow ? AGENT_MODES[1].description : title ?? 'Financial research over QuanTerm\'s data, with every figure checked'}</span></div>
      {!workflow && <button type="button" className="secondary assistant-list-toggle" aria-expanded={listOpen} onClick={() => setListOpen(!listOpen)}>Conversations{threads.length ? ` (${threads.length})` : ''}</button>}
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
          calculator, never from the model; every figure in an answer is cited and checked, and unverified ones are removed. Not investment advice.</p>
      </AssistantSettings>
    </div>
    {workflow ? <AutoQuantSection /> : <div className={`assistant-layout ${listOpen ? 'list-open' : ''}`}>
      <ConversationList threads={threads} active={threadId} disabled={busy} onOpen={id => void openThread(id)} onRename={thread => void rename(thread)} onDelete={thread => void remove(thread)} />
      <div className="results-column">
        {error && <ErrorBanner title="Assistant" onDismiss={() => setError('')}>{error}</ErrorBanner>}
        {notice && <p className="fineprint" role="status">{notice}</p>}
        {status && !ready && <ErrorBanner title="Assistant not ready">{status.error ? status.error : status.provider === 'anthropic' ? 'Set ANTHROPIC_API_KEY in the API environment (or run `ant auth login`) and restart the API.' : !status.reachable ? `Cannot reach ${status.base_url}. Set OLLAMA_BASE_URL (and OLLAMA_API_KEY) and restart the API.` : `Pull the chat model on the endpoint: ollama pull ${status.chat_model}.`}</ErrorBanner>}
        {turns.length === 0
          ? <EmptyState title="Ask about a ticker, a company or your saved research.">
              Quick questions get a direct answer; "why", "analyze" and "review" questions go to specialist analysts, and every figure is cited and checked against QuanTerm&apos;s data. Follow-ups like &quot;and MSFT?&quot; carry on the conversation.
              <span className="chips assistant-examples">{EXAMPLES.map(example => <button key={example} type="button" className="chip-button" onClick={() => void ask(example)}>{example}</button>)}</span>
            </EmptyState>
          : <div className="assistant-thread">
            {turns.map(turn => <TurnView key={turn.id} turn={turn} threadId={threadId} busy={busy} onAnswer={value => void answer(turn, value)} />)}
            <div ref={endRef} />
          </div>}
        <form className="assistant-composer" onSubmit={(event: FormEvent) => { event.preventDefault(); void ask(input); }}>
          <RefPicker refs={refs} onChange={setRefs} disabled={busy} />
          <div className="assistant-input">
            <input className="assistant-focus" aria-label="Focus ticker (optional)" title="Focus ticker (optional)" value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} placeholder="Ticker"
              disabled={busy} onChange={event => setSymbol(event.target.value.toUpperCase())} />
            <input aria-label="Message" value={input} maxLength={2000} disabled={busy || waiting}
              placeholder={waiting ? 'Answer the question above first' : ready ? (refs.length ? 'Ask about the attached work…' : threadId ? 'Ask a follow-up…' : 'Ask a question…') : 'Configure the LLM endpoint to start'}
              onChange={event => setInput(event.target.value)} />
            <button className="primary" type="submit" disabled={busy || waiting || (!input.trim() && !refs.length)}>{busy ? 'Working…' : 'Send'}</button>
          </div>
        </form>
      </div>
    </div>}
  </div>;
}

/** The user's question, then the assistant's turn with what it is waiting for (an interrupt) or what can be done with the answer. */
function TurnView({ turn, threadId, busy, onAnswer }: { turn: ThreadTurn; threadId: string | null; busy: boolean; onAnswer: (value: string) => void }) {
  const refs = turn.refs ?? [];
  return <>
    <div className="assistant-turn user"><span className="section-label">You{refs.length ? ` · ${refs.map(ref => ref.title || `${ref.kind}:${ref.id.slice(0, 8)}`).join(', ')}` : ''}</span><p className="assistant-text">{turn.question}</p></div>
    <AnalysisTurn task={turn}>
      {turn.status === 'waiting' && turn.interrupt && <AskCard ask={turn.interrupt} disabled={busy} onAnswer={onAnswer} />}
      {turn.status === 'succeeded' && threadId && !turn.id.startsWith('pending') && <TurnActions turn={turn} threadId={threadId} />}
    </AnalysisTurn>
  </>;
}

/** A paused turn's question: which ticker to use, with the previous ones as suggestions. */
function AskCard({ ask, disabled, onAnswer }: { ask: Ask; disabled: boolean; onAnswer: (value: string) => void }) {
  const [value, setValue] = useState('');
  return <form className="ask-card" aria-label="The assistant is asking" onSubmit={(event: FormEvent) => { event.preventDefault(); if (value.trim()) onAnswer(value.trim().toUpperCase()); }}>
    <p>{ask.message}</p>
    {!!ask.suggestions?.length && <span className="chips">{ask.suggestions.map(item => <button key={item} type="button" className="chip-button" disabled={disabled} onClick={() => onAnswer(item)}>{item}</button>)}</span>}
    <div className="inline-form">
      <input aria-label="Ticker for this question" placeholder="e.g. AAPL" value={value} pattern={SYMBOL_PATTERN} maxLength={22} disabled={disabled} onChange={event => setValue(event.target.value.toUpperCase())} />
      <button className="primary" type="submit" disabled={disabled || !value.trim()}>Continue</button>
    </div>
  </form>;
}

/** 👍/👎 on an answer, and (administrators) a link to its trace through the admin console. */
function TurnActions({ turn, threadId }: { turn: ThreadTurn; threadId: string }) {
  const [rating, setRating] = useState<number | null>(turn.feedback ?? null);
  const [failed, setFailed] = useState('');
  async function rate(value: number) {
    setFailed('');
    try { await api(`v1/llm/threads/${threadId}/turns/${turn.id}/feedback`, { method: 'POST', body: JSON.stringify({ value }) }); setRating(value); }
    catch (failure) { setFailed(errorMessage(failure)); }
  }
  return <div className="turn-actions">
    <button type="button" className={`text-button ${rating === 1 ? 'chosen' : ''}`} aria-pressed={rating === 1} aria-label="Helpful" onClick={() => void rate(1)}>👍</button>
    <button type="button" className={`text-button ${rating === 0 ? 'chosen' : ''}`} aria-pressed={rating === 0} aria-label="Not helpful" onClick={() => void rate(0)}>👎</button>
    {rating !== null && <small className="fineprint">Thanks for the feedback.</small>}
    {turn.trace_url && <a className="text-link" href={turn.trace_url} target="_blank" rel="noreferrer">Open trace ↗</a>}
    {failed && <small className="fineprint bad">{failed}</small>}
  </div>;
}

/** The user's conversations, newest first. */
function ConversationList({ threads, active, disabled, onOpen, onRename, onDelete }: {
  threads: Thread[]; active: string | null; disabled: boolean; onOpen: (id: string | null) => void; onRename: (thread: Thread) => void; onDelete: (thread: Thread) => void;
}) {
  return <aside className="conversation-list" aria-label="Conversations">
    <button type="button" className="secondary" disabled={disabled} onClick={() => onOpen(null)}>+ New conversation</button>
    {threads.length === 0 ? <p className="fineprint">Your conversations appear here.</p>
      : <ul>{threads.map(thread => <li key={thread.id} className={thread.id === active ? 'active' : ''}>
          <button type="button" className="conversation-open" disabled={disabled} aria-current={thread.id === active ? 'true' : undefined} onClick={() => onOpen(thread.id)}>
            <strong>{thread.title}</strong><small>{new Date(thread.updated_at).toLocaleString()}{thread.turns ? ` · ${thread.turns} answer${thread.turns === 1 ? '' : 's'}` : ''}</small>
          </button>
          <span className="conversation-actions">
            <button type="button" className="text-button" disabled={disabled} aria-label={`Rename ${thread.title}`} onClick={() => onRename(thread)}>Rename</button>
            <button type="button" className="text-button danger" disabled={disabled} aria-label={`Delete ${thread.title}`} onClick={() => onDelete(thread)}>Delete</button>
          </span>
        </li>)}</ul>}
  </aside>;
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
