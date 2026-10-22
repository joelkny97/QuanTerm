"use client";

import { FormEvent, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import type { ChatResponse, ChatTurn, LlmStatus } from '../lib/llm';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';

function Sources({ turn }: { turn: ChatTurn }) {
  if (!turn.sources?.length && !turn.toolCalls?.length) return null;
  return <div className="news-tags wrap assistant-sources">
    {turn.toolCalls?.map((call, index) => <span key={`t${index}`} className="chip action" title={JSON.stringify(call.input)}>{call.tool}</span>)}
    {turn.sources?.map((source, index) => source.url
      ? <a key={index} className="chip" href={source.url} target="_blank" rel="noreferrer">{source.source || source.kind || 'source'}: {source.title.slice(0, 48)}</a>
      : <span key={index} className="chip">{source.title.slice(0, 48)}</span>)}
  </div>;
}

export function AssistantPage() {
  const [symbol, setSymbol] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState<LlmStatus | null>(null);
  const [ingesting, setIngesting] = useState('');
  const endRef = useRef<HTMLDivElement>(null);

  function loadStatus() { api<LlmStatus>('v1/llm/status').then(setStatus).catch(() => setStatus(null)); }
  useEffect(() => {
    loadStatus();
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
  }, []);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth' }); }, [turns, busy]);

  async function send(event: FormEvent) {
    event.preventDefault();
    const prompt = input.trim();
    if (!prompt || busy) return;
    setTurns(current => [...current, { role: 'user', content: prompt }]);
    setInput(''); setBusy(true); setError('');
    try {
      const body = JSON.stringify(symbol ? { prompt, symbol } : { prompt });
      const result = await api<ChatResponse>('v1/llm/chat', { method: 'POST', body });
      setTurns(current => [...current, { role: 'assistant', content: result.answer, sources: result.sources, toolCalls: result.tool_calls }]);
    } catch (failure) {
      setError(errorMessage(failure, 'The assistant is unavailable. Check the LLM endpoint in Settings.'));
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
  return <div className="data-layout">
    <Panel className="data-config" title="Assistant" subtitle="Ask about stocks, companies, filings, news and the entity graph — grounded in QuanTerm's data">
      <div className="form-body">
        <label>Focus ticker (optional)<input value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} placeholder="e.g. AAPL"
          onChange={event => setSymbol(event.target.value.toUpperCase())} /></label>
        <div className="metrics-grid">
          <KpiTile label={status?.provider === 'anthropic' ? 'Claude' : 'Endpoint'} value={status ? (status.reachable ? 'Ready' : 'Offline') : '—'} detail={status?.provider === 'anthropic' ? (status?.authenticated ? 'API key set' : 'no API key') : (status?.base_url || '')} tone={status?.reachable ? 'positive' : 'negative'} />
          <KpiTile label="Chat model" value={status?.chat_model?.split(':')[0] || '—'} detail={status?.chat_ready ? 'ready' : status?.provider === 'anthropic' ? 'needs key' : 'not pulled'} tone={status?.chat_ready ? 'positive' : ''} />
          <KpiTile label="Embeddings" value={(status?.embed_model || '—').split('/').pop() || '—'} detail={status?.embed_ready ? `${status?.embed_provider} · ${status?.embed_dim}-dim` : 'unavailable'} tone={status?.embed_ready ? 'positive' : ''} />
          <KpiTile label="Indexed" value={status ? String(status.vectors) : '—'} detail="documents embedded" />
        </div>
        <button type="button" className="secondary" disabled={!!ingesting && !ingesting.includes('Embedded') && !ingesting.includes('check')} onClick={() => void ingest()}>
          {ingesting && !ingesting.includes('Embedded') && !ingesting.includes('check') ? ingesting : symbol ? `Ingest news for ${symbol}` : 'Ingest stored news'}
        </button>
        {ingesting && (ingesting.includes('Embedded') || ingesting.includes('check')) && <p className="fineprint">{ingesting}</p>}
        <p className="fineprint">{status?.provider === 'anthropic' ? `Chat runs on Claude (${status?.chat_model || 'configured model'}); embeddings run locally on CPU.` : `Chat and embeddings run on the configured Ollama endpoint.`} Answers cite retrieved news and filings; exact figures come from tool calls. Not investment advice.</p>
      </div>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Assistant">{error}</ErrorBanner>}
      {status && !ready && <ErrorBanner title="Assistant not ready">{status.error ? status.error : status.provider === 'anthropic' ? 'Set ANTHROPIC_API_KEY in the API environment (or run `ant auth login`) and restart the API.' : !status.reachable ? `Cannot reach ${status.base_url}. Set OLLAMA_BASE_URL (and OLLAMA_API_KEY) and restart the API.` : `Pull the chat model on the endpoint: ollama pull ${status.chat_model}.`}</ErrorBanner>}
      {turns.length === 0 && !busy
        ? <EmptyState title="Ask about anything in your data.">Try "What's the latest on AAPL and its most recent revenue?" or "Which tickers are co-mentioned with NVDA this month?" Answers are grounded in your embedded news and the fundamentals, events, options and graph services.</EmptyState>
        : <div className="assistant-thread">
          {turns.map((turn, index) => <div key={index} className={`assistant-turn ${turn.role}`}>
            <span className="section-label">{turn.role === 'user' ? 'You' : 'Assistant'}</span>
            <p className="assistant-text">{turn.content}</p>
            <Sources turn={turn} />
          </div>)}
          {busy && <div className="assistant-turn assistant"><span className="section-label">Assistant</span><p className="assistant-text">Thinking…</p></div>}
          <div ref={endRef} />
        </div>}
      <form className="assistant-input" onSubmit={send}>
        <input value={input} maxLength={4000} disabled={busy} placeholder={ready ? 'Ask a question…' : 'Configure the LLM endpoint to start'} onChange={event => setInput(event.target.value)} />
        <button className="primary" type="submit" disabled={busy || !input.trim()}>{busy ? 'Thinking…' : 'Send'}</button>
      </form>
    </div>
  </div>;
}
