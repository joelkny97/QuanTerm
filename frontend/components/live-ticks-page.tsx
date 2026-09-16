"use client";
import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import type { MarketRow } from '../lib/types';
import { WorkspaceHeader } from './workspace-header';
import { StockChart } from './stock-chart';

type Subscription = {symbol: string; source: string};
type Source = {id: string; label: string; kind: string; configured: boolean; reason?: string};
type Quote = {price?: number; timestamp?: string; currency?: string};
type Stream = Subscription & {kind: string; status: string; error?: string; latest: Quote | null; quote: Quote | null; stale: boolean; history?: {state:string; message:string; source?:string}; rows: MarketRow[]};
type Session = {id: string; active: boolean; interval: number; streams: Stream[]};
const defaults = ['AMZN', 'AAPL', 'MSFT'].map(symbol => ({symbol, source: 'yahoo_stream'}));

export function LiveTicksPage() {
  const [subscriptions, setSubscriptions] = useState<Subscription[]>(defaults);
  const [sources, setSources] = useState<Source[]>([]);
  const [symbol, setSymbol] = useState('SPY');
  const [source, setSource] = useState('yahoo_stream');
  const [interval, setInterval] = useState(60);
  const [lookback, setLookback] = useState(86400);
  const [live, setLive] = useState(true);
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState('');
  const lastRows = useRef(new Map<string, {encoded: string; rows: MarketRow[]}>());
  const selection = JSON.stringify(subscriptions);
  useEffect(() => { void api<{sources: Source[]}>('v1/sources').then(data => setSources(data.sources.filter(s => ['stream','quotes'].includes(s.kind)))).catch(e => setError(String(e))); }, []);

  useEffect(() => {
    if (!live || !subscriptions.length) return;
    let disposed = false;
    let sessionId = '';
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    setError('');
    lastRows.current.clear();
    const stop = (id: string) => fetch(`/api/v1/live-sessions/${id}/stop`, {method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}', keepalive: true}).catch(() => {});
    function display(value: Session) {
      // Keep chart props stable on heartbeat-only responses.
      for (const stream of value.streams) {
        const key = `${stream.source}:${stream.symbol}`;
        const encoded = JSON.stringify(stream.rows);
        const previous = lastRows.current.get(key);
        if (previous?.encoded === encoded) stream.rows = previous.rows;
        else lastRows.current.set(key, {encoded, rows: stream.rows});
      }
      setSession(value);
    }
    async function poll() {
      try {
        const value = await api<Session>(`v1/live-sessions/${sessionId}`, {signal: controller.signal});
        if (disposed) return;
        display(value); setError('');
        if (!value.active) { setLive(false); setError('Live session ended. Switch live ticks on to reconnect.'); return; }
      } catch (error) {
        if (disposed) return;
        setError(error instanceof Error ? error.message : 'Live update failed.');
      }
      if (!disposed) timer = setTimeout(poll, 2000);
    }
    // Do not abort session creation: if it completes after unmount, stop its ID.
    void api<Session>('v1/live-sessions', {method: 'POST', body: JSON.stringify({subscriptions, interval, lookback})}).then(value => {
      sessionId = value.id;
      if (disposed) { void stop(value.id); return; }
      display(value); void poll();
    }).catch(error => { if (!disposed) {setError(error instanceof Error ? error.message : 'Unable to start live session.'); setLive(false);} });
    return () => { disposed = true; clearTimeout(timer); controller.abort(); if (sessionId) void stop(sessionId); };
  // Serialized subscriptions avoid restarts from quote/render updates.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live, selection, interval, lookback]);

  function add() {
    const normalized = symbol.trim().toUpperCase();
    if (!/^[A-Z][A-Z0-9.\-]{0,19}$/.test(normalized)) {setError('Enter a valid provider ticker.'); return;}
    if (subscriptions.length >= 6 || subscriptions.some(s => s.symbol === normalized && s.source === source)) {setError('Select up to six distinct symbol/source pairs.'); return;}
    setSubscriptions(items => [...items, {symbol:normalized, source}]);
  }
  const streams = subscriptions.map(item => session?.streams.find(s => s.symbol === item.symbol && s.source === item.source));
  return <><WorkspaceHeader /><main><div className="page-heading"><div><span className="eyebrow">LIVE MARKET DESK</span><h1>Live ticks &amp; quotes</h1><p>Persistent subscriptions with observed-price candles for each selected feed.</p></div><label className="live-switch"><input type="checkbox" role="switch" aria-label="Live ticks" checked={live} disabled={!subscriptions.length} onChange={e => setLive(e.target.checked)} />Live ticks {live ? 'on' : 'off'}</label></div>
    <section className="panel live-controls"><label>Symbol<input value={symbol} onChange={e => setSymbol(e.target.value)} /></label><label>Stream / quote source<select value={source} onChange={e => setSource(e.target.value)}>{sources.map(s => <option key={s.id} value={s.id} disabled={!s.configured}>{s.label}{s.configured ? '' : ' · not configured'}</option>)}</select></label><button className="primary" onClick={add}>Add stream</button><label>Candle interval<select value={interval} onChange={e => setInterval(Number(e.target.value))}><option value={15}>15 seconds</option><option value={60}>1 minute</option><option value={300}>5 minutes</option></select></label><label>History window<select value={lookback} onChange={e => setLookback(Number(e.target.value))}><option value={3600}>Past hour</option><option value={86400}>Past 24 hours</option><option value={432000}>Past 5 days</option></select></label></section>
    <p className="fineprint" role="status">{live ? 'Live session active · display refreshes every 2 seconds' : 'Live ticks paused · last received data retained'}</p>
    {error && <p role="alert" className="error-banner">{error}</p>}
    <div className="live-grid">{subscriptions.map((item, index) => { const stream = streams[index]; const quote = stream?.latest; return <section className="panel" key={`${item.source}:${item.symbol}`}><div className="panel-heading"><div><h2>{item.symbol} <span className="fineprint">{item.source}</span></h2><p>{stream?.status || 'Connecting'}{stream?.stale ? ' · delayed / stale' : ''}</p></div><button className="secondary" aria-label={`Remove ${item.symbol} ${item.source}`} onClick={() => setSubscriptions(items => items.filter(s => s !== item))}>Remove</button></div><div className="live-quote"><strong>{quote?.price?.toLocaleString('en-US', {maximumFractionDigits: 6}) ?? '—'}</strong><span>{quote?.currency || ''} · {quote?.timestamp ? new Date(quote.timestamp).toLocaleString() : 'Waiting for provider quote'}</span></div>{stream?.history && <p className="history-note">History · {stream.history.message}</p>}{stream?.error && <p className="error-banner">{stream.error}</p>}{stream?.rows.length ? <StockChart symbol={item.symbol} rows={stream.rows} observations intervalSeconds={session?.interval ?? interval} /> : <div className="live-empty">Loading saved or historical candles. Live prices will extend the chart as they arrive.</div>}<p className="retention">{stream?.kind === 'quotes' ? 'Sampled quotes; provider cache and rate limits apply.' : 'Candles use received stream prices.'} Drag to zoom, Shift-drag to pan, or use the navigator. All resets the time range. Historical traded volume and received live-update counts have separate panes. Latest candle may still be forming.</p></section>; })}</div>
    <p className="fineprint">Quote fallback refreshes every 30 seconds (Alpha Vantage cache: 5 minutes). Provider timestamps may be delayed. Up to 3,000 saved/history candles per feed. Live bars are saved every 15 seconds and on stop. Changing the history window or candle interval reloads matching history; no prices are invented across gaps. Unattended sessions expire after 30 seconds without a display heartbeat.</p>
  </main></>;
}
