"use client";


import { FormEvent, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

interface Ticker { symbol: string; source: string }
interface Quote extends Ticker { price?: number; change_percent?: number; timestamp?: string; status: string; error?: string; currency?: string }
interface Source { id: string; label: string; kind: string; configured: boolean }

export function TickerTape() {
  const [tickers, setTickers] = useState<Ticker[]>([]);
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [symbol, setSymbol] = useState('');
  const [source, setSource] = useState('yahoo_quotes');
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [revision, setRevision] = useState(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function load() {
      setRefreshing(true);
      try {
        const [watch, feeds] = await Promise.all([api<{tickers: Ticker[]}>('v1/watchlist', { signal: controller.signal }), api<{sources: Source[]}>('v1/sources', { signal: controller.signal })]);
        if (controller.signal.aborted) return;
        setTickers(watch.tickers); setSources(feeds.sources);
        const result = await api<{quotes: Quote[]}>('v1/data/quotes', { method: 'POST', body: '{}', signal: controller.signal });
        if (!controller.signal.aborted) { setQuotes(result.quotes); setError(''); }
      } catch (error) {
        if (!controller.signal.aborted) setError(error instanceof Error ? error.message : 'Market monitor unavailable.');
      } finally {
        if (!controller.signal.aborted) { setRefreshing(false); timer = setTimeout(load, 60000); }
      }
    }
    void load();
    return () => { mounted.current = false; controller.abort(); clearTimeout(timer); };
  }, [revision]);
  async function change(item: Ticker, action = 'add') {
    try {
      const result = await api<{tickers: Ticker[]}>('v1/watchlist', { method: 'POST', body: JSON.stringify({ ...item, action }) });
      if (mounted.current) { setTickers(result.tickers); setSymbol(''); setRevision(value => value + 1); }
    } catch (error) { if (mounted.current) setError(error instanceof Error ? error.message : 'Unable to save ticker.'); }
  }
  function add(event: FormEvent) { event.preventDefault(); void change({ symbol, source }); }
  return <section className="market-monitor" aria-label="Market monitor">
    <div className="monitor-heading"><span><i className="live-dot" />MARKET MONITOR</span><span>{refreshing ? 'Refreshing feeds…' : 'Updates every 60s · quotes may be delayed'}</span><button onClick={() => setRevision(value => value + 1)} disabled={refreshing}>Refresh</button></div>
    <div className="ticker-tape">{tickers.map(item => {
      const quote = quotes.find(quote => quote.symbol === item.symbol && quote.source === item.source);
      return <article className="ticker-card" key={`${item.source}:${item.symbol}`}><div><strong>{item.symbol}</strong><button aria-label={`Remove ${item.symbol} ${item.source}`} onClick={() => change(item, 'remove')}>×</button></div><div className="ticker-price"><b>{quote?.price?.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) ?? '—'}</b><span className={(quote?.change_percent ?? 0) >= 0 ? 'positive' : 'negative'}>{quote?.change_percent === undefined || quote?.change_percent === null ? '' : `${quote.change_percent >= 0 ? '+' : ''}${quote.change_percent.toFixed(2)}%`}</span></div><small>{item.source.replaceAll('_', ' ')} · {quote?.currency || 'USD'}</small><small>{quote?.status === 'ok' ? quote.timestamp : quote?.status === 'stale' ? 'Stale · refresh failed' : quote?.error || 'Waiting for provider'}</small></article>;
    })}{!tickers.length && <p>Add a ticker to monitor market prices.</p>}</div>
    <details className="watch-settings"><summary>Manage saved tickers</summary><form onSubmit={add}><label>Symbol<input aria-label="Watchlist symbol" value={symbol} required maxLength={20} onChange={e => setSymbol(e.target.value.toUpperCase())} placeholder="AMZN" /></label><label>Feed<select value={source} onChange={e => setSource(e.target.value)}>{sources.filter(value => value.kind === 'quotes').map(value => <option key={value.id} value={value.id} disabled={!value.configured}>{value.label}{!value.configured ? ' · configure API key' : ''}</option>)}</select></label><button className="primary" type="submit">Save ticker</button></form></details>
    {error && <p className="monitor-error" role="alert">{error} Displayed prices may be stale.</p>}
  </section>;
}
