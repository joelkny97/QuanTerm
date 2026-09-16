"use client";

import { useEffect, useState } from 'react';
import { WorkspaceHeader } from '../../components/workspace-header';
import { api } from '../../lib/api';

interface Source { id: string; label: string; provider: string; kind: string; configured: boolean; reason: string | null }
export default function SourcesPage() {
  const [sources, setSources] = useState<Source[]>([]);
  const [error, setError] = useState('');
  function refresh() { api<{sources: Source[]}>('v1/sources').then(result => { setSources(result.sources); setError(''); }).catch(error => setError(error.message)); }
  useEffect(refresh, []);
  return <><WorkspaceHeader /><main><div className="page-heading"><div><span className="eyebrow">CONNECTIVITY</span><h1>Data sources</h1><p>Provider configuration stays on the Python API server.</p></div><button className="secondary" onClick={refresh}>Refresh status</button></div>{error && <p className="error-banner" role="alert">{error}</p>}<div className="source-grid">{sources.map(source => <section key={source.id} className="panel source-card"><div><span className="eyebrow">{source.kind.toUpperCase()}</span><span className={`source-status ${source.configured ? 'positive' : 'negative'}`}>{source.configured ? 'Configured' : 'Setup needed'}</span></div><h2>{source.label}</h2><code>{source.id}</code><p>{source.reason || 'Ready to request. Provider availability, delay, and account entitlements are checked when data is fetched.'}</p></section>)}</div><section className="panel source-instructions"><h2>Server configuration</h2><p>Sources are defined in <code>configs/api_sources.yaml</code>. Set <code>QUANTERM_SOURCES_CONFIG</code> to use another server-owned file. Restart Flask after changing it.</p><p>For Alpha Vantage, set <code>ALPHAVANTAGE_API_KEY</code> in the API environment before starting Flask. Full or adjusted history can require a provider subscription. No key is sent to the browser.</p><p>Yahoo history and chart quotes use public endpoints. Options use the configured Yahoo session adapter; access may be unavailable. The tick stream is a bounded websocket capture.</p><p>Watchlist prices refresh every minute. Yahoo quotes are cached for 30 seconds and Alpha Vantage quotes for 5 minutes to reduce requests. Provider timestamps remain visible.</p></section></main></>;
}
