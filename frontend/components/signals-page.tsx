"use client";

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage, price } from '../lib/format';
import { useStreamEvents } from '../lib/market-socket';
import { actionTone, changesLabel, targetLabel, type ArmedStrategy, type LiveSignal } from '../lib/signals';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

export function SignalsPage() {
  const [armed, setArmed] = useState<ArmedStrategy[] | null>(null);
  const [feed, setFeed] = useState<LiveSignal[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const [list, signals] = await Promise.all([api<{ armed: ArmedStrategy[] }>('v1/signals/armed'), api<{ signals: LiveSignal[] }>('v1/signals?limit=50')]);
      setArmed(list.armed); setFeed(signals.signals);
    } catch (failure) { setError(errorMessage(failure, 'Unable to load signals.')); setArmed(current => current ?? []); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  // New signals are pushed by the stream service; refresh when one arrives.
  useStreamEvents(useCallback(event => { if (event.type === 'signal') void refresh(); }, [refresh]));

  async function act(key: string, request: Promise<unknown>) {
    setBusy(key); setError('');
    try { await request; await refresh(); } catch (failure) { setError(errorMessage(failure, 'Request failed.')); await refresh(); } finally { setBusy(null); }
  }

  return <div className="results-column">
      {error && <ErrorBanner title="Signals request failed" onDismiss={() => setError('')}>{error}</ErrorBanner>}
      <Panel title="Armed strategies" subtitle="Evaluated on each completed daily bar · same engine as the backtest" actions={<Link className="text-link" href="/backtest">Arm from a backtest or portfolio backtest →</Link>}>
        {armed && armed.length ? <div className="table-scroll"><table><thead><tr><th>Strategy</th><th>Symbol</th><th>Target</th><th>Last action</th><th>Session</th><th>Status</th><th /></tr></thead>
          <tbody>{armed.map(item => <tr key={item.id}>
            <td className="text">{item.name}{item.last_error && <small className="error" title={item.last_error}> · last check failed</small>}</td>
            <td>{item.symbol}</td>
            <td className="text">{targetLabel(item.latest)}</td>
            <td className={actionTone(item.latest?.action ?? '')}>{item.latest?.action ?? '—'}</td>
            <td>{item.latest?.session ?? '—'}</td>
            <td><span className="subtle-badge">{item.status}</span></td>
            <td className="row-actions">
              <button className="text-button" disabled={busy === item.id} onClick={() => void act(item.id, api(`v1/signals/armed/${item.id}/run`, { method: 'POST', body: '{}' }))}>Check now</button>
              <button className="text-button" disabled={busy === item.id} onClick={() => void act(item.id, api(`v1/signals/armed/${item.id}`, { method: 'PATCH', body: JSON.stringify({ status: item.status === 'active' ? 'paused' : 'active' }) }))}>{item.status === 'active' ? 'Pause' : 'Resume'}</button>
              <button className="text-button" disabled={busy === item.id} onClick={() => void act(item.id, api(`v1/signals/armed/${item.id}`, { method: 'DELETE' }))}>Disarm</button>
            </td>
          </tr>)}</tbody></table></div>
          : armed ? <EmptyState title="No armed strategies yet.">Run a backtest, then choose <strong>Arm live</strong> to get a signal after every completed session.</EmptyState> : <p className="empty-small">Loading…</p>}
      </Panel>
      <Panel title="Signal feed" subtitle="One entry per strategy and session; the target applies from the next open">
        {feed.length ? <div className="table-scroll"><table><thead><tr><th>Session</th><th>Strategy</th><th>Symbol</th><th>Action</th><th>Target</th><th>Close</th><th>Reason</th></tr></thead>
          <tbody>{feed.map(signal => <tr key={signal.id}><td>{signal.session}</td><td className="text">{signal.name}</td><td>{signal.symbol}</td>
            <td className={actionTone(signal.action)}>{signal.action}</td><td className="text">{targetLabel(signal)}</td><td>{price(signal.close)}</td><td className="text muted">{signal.kind === 'portfolio' && signal.changes?.length ? changesLabel(signal) : signal.reason}</td></tr>)}</tbody></table></div>
          : <p className="empty-small">Signals appear here as sessions complete.</p>}
        <p className="retention">Signals are research output, not orders: nothing is sent to a broker. The stream service checks armed strategies every few minutes (QUANTERM_SIGNAL_EVERY).</p>
      </Panel>
  </div>;
}

/** Compact feed for the Markets home. */
export function SignalFeed() {
  const [feed, setFeed] = useState<LiveSignal[] | null>(null);
  const load = useCallback(() => { api<{ signals: LiveSignal[] }>('v1/signals?limit=6').then(value => setFeed(value.signals)).catch(() => setFeed(current => current ?? [])); }, []);
  useEffect(load, [load]);
  useStreamEvents(useCallback(event => { if (event.type === 'signal') load(); }, [load]));
  return <Panel title="Live signals" actions={<Link className="text-link" href="/signals">Signals →</Link>}>
    {feed && feed.length ? <div className="table-scroll"><table><thead><tr><th>Session</th><th>Symbol</th><th>Action</th><th>Target</th></tr></thead>
      <tbody>{feed.map(signal => <tr key={signal.id}><td>{signal.session}</td><td>{signal.symbol}</td><td className={actionTone(signal.action)}>{signal.action}</td><td className="text">{targetLabel(signal)}</td></tr>)}</tbody></table></div>
      : <p className="empty-small">{feed ? 'Arm a strategy from the backtest lab to see its signals here.' : 'Loading…'}</p>}
  </Panel>;
}
