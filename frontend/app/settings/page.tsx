"use client";

import { useEffect, useState } from 'react';
import { ErrorBanner } from '../../components/ui/feedback';
import { PageHeading, Panel } from '../../components/ui/panel';
import { api } from '../../lib/api';
import { errorMessage } from '../../lib/format';
import type { DataSource } from '../../lib/types';
import type { LlmStatus } from '../../lib/llm';

type Workers = { backend: 'local' | 'celery'; broker: string | null; reachable: boolean; workers: { name: string; queues: string[]; active: number | null }[] };
type NewsSource = { key: string; label: string; kind: string; requires: string | null; configured: boolean };

export default function SettingsPage() {
  const [sources, setSources] = useState<DataSource[]>([]);
  const [newsSources, setNewsSources] = useState<NewsSource[]>([]);
  const [workers, setWorkers] = useState<Workers | null>(null);
  const [llm, setLlm] = useState<LlmStatus | null>(null);
  const [error, setError] = useState('');
  function refresh() {
    api<{ sources: DataSource[] }>('v1/sources').then(result => { setSources(result.sources); setError(''); }).catch(error => setError(errorMessage(error)));
    api<{ sources: NewsSource[] }>('v1/news/catalog').then(result => setNewsSources(result.sources)).catch(error => setError(errorMessage(error)));
    api<Workers>('v1/workers').then(setWorkers).catch(error => setError(errorMessage(error)));
    api<LlmStatus>('v1/llm/status').then(setLlm).catch(() => setLlm(null));
  }
  useEffect(refresh, []);
  return <div className="page">
    <PageHeading eyebrow="Settings" title="Data sources" description="Provider configuration stays on the Python API server. Theme and navigation preferences are saved in this browser."><button className="secondary" onClick={refresh}>Refresh status</button></PageHeading>
    {error && <ErrorBanner>{error}</ErrorBanner>}
    <div className="source-grid">{sources.map(source => <section key={source.id} className="panel source-card">
      <div><span className="section-label">{source.kind}</span><span className={`status-pill ${source.configured ? 'ok' : 'bad'}`}>{source.configured ? 'Configured' : 'Setup needed'}</span></div>
      <h2>{source.label}</h2>
      <code>{source.id}</code>
      <p>{source.reason || 'Ready to request. Provider availability, delay, and account entitlements are checked when data is fetched.'}</p>
    </section>)}</div>
    <Panel title="News & social sources" subtitle="Providers used by the News & social feed and the Markets home top news">
      <div className="source-grid">{newsSources.map(source => <section key={source.key} className="panel source-card">
        <div><span className="section-label">{source.kind}</span><span className={`status-pill ${source.configured ? 'ok' : 'bad'}`}>{source.configured ? 'Configured' : 'Setup needed'}</span></div>
        <h2>{source.label}</h2>
        <code>{source.key}</code>
        <p>{source.requires ? <>Set <code>{source.requires}</code> in the API environment to enable this source.</> : 'Free source; no credentials required.'}</p>
      </section>)}</div>
    </Panel>
    <Panel title="Assistant (LLM)" subtitle={llm ? (llm.provider === 'anthropic' ? 'Claude via the Anthropic API' : `Ollama · ${llm.base_url}`) : 'Checking…'}
      actions={llm && <span className={`status-pill ${llm.reachable && llm.chat_ready ? 'ok' : 'bad'}`}>{!llm.reachable ? 'Not ready' : llm.chat_ready ? 'Ready' : 'Model unavailable'}</span>}>
      {llm && <div className="table-scroll"><table><thead><tr><th>Setting</th><th>Value</th><th>Status</th></tr></thead>
        <tbody>
          <tr><td>Chat provider</td><td className="text">{llm.provider}{llm.provider === 'ollama' ? ` · ${llm.base_url}` : ''}{llm.authenticated ? ' (authenticated)' : ''}</td><td><span className={`status-pill ${llm.reachable ? 'ok' : 'bad'}`}>{llm.reachable ? 'Ready' : 'Not ready'}</span></td></tr>
          <tr><td>Chat model</td><td className="text">{llm.chat_model}</td><td><span className={`status-pill ${llm.chat_ready ? 'ok' : 'bad'}`}>{llm.chat_ready ? 'Ready' : 'Unavailable'}</span></td></tr>
          <tr><td>Embeddings</td><td className="text">{llm.embed_provider} · {llm.embed_model} · {llm.embed_dim}-dim</td><td><span className={`status-pill ${llm.embed_ready ? 'ok' : 'bad'}`}>{llm.embed_ready ? 'Ready' : 'Unavailable'}</span></td></tr>
          <tr><td>Indexed documents</td><td className="text">{llm.vectors}</td><td>—</td></tr>
        </tbody></table></div>}
      <p className="retention">Pick the chat backend with <code>QUANTERM_LLM_PROVIDER</code>: <code>anthropic</code> (Claude — set <code>ANTHROPIC_API_KEY</code>, no GPU, embeddings run locally on CPU via fastembed) or <code>ollama</code> (set <code>OLLAMA_BASE_URL</code> and pull the models). Override models with <code>QUANTERM_LLM_MODEL</code> / <code>QUANTERM_EMBED_MODEL</code>, then restart Flask. {llm?.error ? `Last error: ${llm.error}` : ''}</p>
    </Panel>
    <Panel title="Background workers" subtitle={workers ? (workers.backend === 'celery' ? `Celery · ${workers.broker}` : 'Local thread pool inside the API process') : 'Checking…'}
      actions={workers && <span className={`status-pill ${workers.reachable && workers.workers.length ? 'ok' : 'bad'}`}>{!workers.reachable ? 'Broker unreachable' : workers.workers.length ? `${workers.workers.length} online` : 'No workers'}</span>}>
      {workers && workers.workers.length > 0 && <div className="table-scroll"><table><thead><tr><th>Worker</th><th>Queues</th><th>Active tasks</th></tr></thead>
        <tbody>{workers.workers.map(worker => <tr key={worker.name}><td>{worker.name}</td><td className="text">{worker.queues.join(', ')}</td><td>{worker.active ?? '—'}</td></tr>)}</tbody></table></div>}
      <p className="retention">{workers?.backend === 'celery'
        ? 'Jobs are stored in the research database and survive API restarts. Start workers with: celery -A quanterm.tasks.celery_app worker -Q backtest,research,data'
        : 'Set QUANTERM_BROKER_URL (for example redis://127.0.0.1:6379/0) and start a Celery worker to run jobs outside the API process and keep them across restarts.'}</p>
    </Panel>
    <section className="panel source-instructions">
      <h2>Server configuration</h2>
      <p>Sources are defined in <code>configs/api_sources.yaml</code>. Set <code>QUANTERM_SOURCES_CONFIG</code> to use another server-owned file. Restart Flask after changing it.</p>
      <p>For Alpha Vantage, set <code>ALPHAVANTAGE_API_KEY</code> in the API environment before starting Flask. Full or adjusted history can require a provider subscription. No key is sent to the browser.</p>
      <p>For Unusual Whales news headlines and option-flow alerts, set <code>UW_API_TOKEN</code> in the API environment (a paid API; see <code>https://api.unusualwhales.com/docs</code>) and restart Flask. In Docker, set it in <code>.env</code> as <code>UW_API_TOKEN</code>, which <code>compose.yaml</code> passes to the <code>api</code>, <code>worker</code>, <code>worker-ml</code>, and <code>beat</code> services. No token is sent to the browser.</p>
      <p>Yahoo history and chart quotes use public endpoints. Options use the configured Yahoo session adapter; access may be unavailable. The tick stream is a bounded websocket capture.</p>
      <p>Watchlist prices refresh every minute. Yahoo quotes are cached for 30 seconds and Alpha Vantage quotes for 5 minutes to reduce requests. Provider timestamps remain visible.</p>
    </section>
  </div>;
}
