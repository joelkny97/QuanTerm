"use client";

import { FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import { STATUS_LABELS, type Provider, type SourceKind, type SourceSettings } from '../lib/sources';
import { refreshSources } from '../lib/sources-client';
import { ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

const KIND_LABELS: Record<SourceKind, string> = { history: 'Price history', quotes: 'Quotes', options: 'Option chains', stream: 'Live ticks' };
const TONE: Record<Provider['status'], string> = { ready: 'ok', optional: 'ok', needs_key: 'bad', off: '' };

function ProviderCard({ provider, manage, onSaved }: { provider: Provider; manage: boolean; onSaved: (message: string) => Promise<void> }) {
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState('');
  const [test, setTest] = useState<{ ok: boolean; detail: string; ms: number } | null>(null);
  const [error, setError] = useState('');
  const credential = provider.credential;

  async function change(body: Record<string, unknown>, done: string) {
    setBusy('save'); setError('');
    try { await api(`v1/data-sources/${provider.key}`, { method: 'PATCH', body: JSON.stringify(body) }); setValue(''); await onSaved(done); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(''); }
  }

  async function runTest() {
    setBusy('test'); setTest(null); setError('');
    try { setTest(await api(`v1/data-sources/${provider.key}/test`, { method: 'POST', body: '{}' })); }
    catch (failure) { setError(errorMessage(failure)); }
    finally { setBusy(''); }
  }

  return <section className={`panel source-card provider-card ${provider.enabled ? '' : 'off'}`} aria-label={provider.label}>
    <div className="provider-head">
      <h2>{provider.label}</h2>
      <span className={`status-pill ${TONE[provider.status]}`}>{STATUS_LABELS[provider.status]}</span>
    </div>
    <p>{provider.summary}</p>
    <ul className="chips capability-chips">{provider.capabilities.map(capability => <li key={capability}>{capability}</li>)}</ul>
    {provider.limits && <p className="fineprint">{provider.limits}</p>}
    {credential && <p className="fineprint">{credential.label}: {credential.origin
      ? <><strong>{credential.hint}</strong> · from {credential.origin === 'settings' ? 'these settings' : <>the server environment (<code>{credential.env}</code>)</>}</>
      : credential.required ? 'not set' : 'not set (optional)'}</p>}
    {manage && <div className="provider-actions">
      {credential && <form className="inline-form" onSubmit={(event: FormEvent) => { event.preventDefault(); if (value.trim()) void change({ credential: value }, `Saved the ${provider.label} ${credential.label.toLowerCase()}.`); }}>
        <input aria-label={`${provider.label} ${credential.label}`} type={credential.secret ? 'password' : 'text'} autoComplete="off" placeholder={credential.origin ? 'Replace…' : credential.label}
          value={value} onChange={event => setValue(event.target.value)} />
        <button className="secondary" type="submit" disabled={!!busy || !value.trim()}>Save</button>
      </form>}
      <div className="button-row">
        <button type="button" className="text-button" disabled={!!busy} onClick={() => void runTest()}>{busy === 'test' ? 'Testing…' : 'Test connection'}</button>
        <button type="button" className="text-button" disabled={!!busy} onClick={() => void change({ enabled: !provider.enabled }, `${provider.label} turned ${provider.enabled ? 'off' : 'on'}.`)}>
          {provider.enabled ? 'Turn off' : 'Turn on'}</button>
        {credential?.origin === 'settings' && <button type="button" className="text-button danger" disabled={!!busy} onClick={() => void change({ clear: true }, `Removed the saved ${provider.label} key.`)}>Remove saved key</button>}
        {provider.signup && !credential?.origin && <a className="text-link" href={provider.signup} target="_blank" rel="noreferrer">Get a key ↗</a>}
      </div>
    </div>}
    {test && <p className={`fineprint ${test.ok ? 'ok' : 'bad'}`} role="status">{test.ok ? '✓ ' : '✗ '}{test.detail} · {test.ms} ms</p>}
    {error && <p className="fineprint bad" role="alert">{error}</p>}
  </section>;
}

/** Settings → Data sources: every provider, its key and status, and the default source per kind. The one place sources are configured. */
export function DataSourcesPanel() {
  const [data, setData] = useState<SourceSettings | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => setData(await api<SourceSettings>('v1/data-sources')), []);
  useEffect(() => { load().catch(failure => setError(errorMessage(failure))); }, [load]);

  async function saved(message: string) { refreshSources(); await load(); setNotice(message); }

  async function setDefault(kind: SourceKind, source: string) {
    setError(''); setNotice('');
    try { setData(await api<SourceSettings>('v1/data-sources/defaults', { method: 'PUT', body: JSON.stringify({ [kind]: source }) })); refreshSources(); setNotice(`Default ${KIND_LABELS[kind].toLowerCase()} source updated.`); }
    catch (failure) { setError(errorMessage(failure)); }
  }

  return <section id="data-sources" className="data-sources">
    <Panel title="Data sources" subtitle={data?.can_manage ? 'Provider keys, which providers are on, and the default source every data page starts with' : 'Provider status (an administrator manages keys and defaults)'}>
      <div className="form-body">
        {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
        {notice && <p className="fineprint ok" role="status">{notice}</p>}
        {data && <div className="source-defaults">{data.kinds.map(kind => <label key={kind}>Default {KIND_LABELS[kind].toLowerCase()}
          <select aria-label={`Default ${KIND_LABELS[kind].toLowerCase()} source`} value={data.defaults[kind]} disabled={!data.can_manage} onChange={event => void setDefault(kind, event.target.value)}>
            {data.sources.filter(source => source.kind === kind).map(source => <option key={source.id} value={source.id} disabled={!source.configured}>{source.label}{source.configured ? '' : ' · needs setup'}</option>)}
          </select></label>)}</div>}
        <p className="fineprint">Keys are stored encrypted on the server and never sent to the browser; a key saved here wins over the same key in the server environment. Quotes are cached briefly (Yahoo 30 s, Alpha Vantage 5 min, others 1 min) and price history is cached locally, to stay within free-plan limits.</p>
      </div>
    </Panel>
    <div className="source-grid">{data?.providers.map(provider => <ProviderCard key={provider.key} provider={provider} manage={data.can_manage} onSaved={saved} />)}</div>
  </section>;
}
