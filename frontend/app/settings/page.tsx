"use client";

import { useEffect, useState } from 'react';
import { ErrorBanner } from '../../components/ui/feedback';
import { PageHeading, Panel } from '../../components/ui/panel';
import { api } from '../../lib/api';
import { errorMessage } from '../../lib/format';
import type { DataSource } from '../../lib/types';

type Workers = { backend: 'local' | 'celery'; broker: string | null; reachable: boolean; workers: { name: string; queues: string[]; active: number | null }[] };

export default function SettingsPage() {
  const [sources, setSources] = useState<DataSource[]>([]);
  const [workers, setWorkers] = useState<Workers | null>(null);
  const [error, setError] = useState('');
  function refresh() {
    api<{ sources: DataSource[] }>('v1/sources').then(result => { setSources(result.sources); setError(''); }).catch(error => setError(errorMessage(error)));
    api<Workers>('v1/workers').then(setWorkers).catch(error => setError(errorMessage(error)));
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
      <p>Yahoo history and chart quotes use public endpoints. Options use the configured Yahoo session adapter; access may be unavailable. The tick stream is a bounded websocket capture.</p>
      <p>Watchlist prices refresh every minute. Yahoo quotes are cached for 30 seconds and Alpha Vantage quotes for 5 minutes to reduce requests. Provider timestamps remain visible.</p>
    </section>
  </div>;
}
