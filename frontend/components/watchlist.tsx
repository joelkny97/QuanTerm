"use client";

import Link from 'next/link';
import { FormEvent, useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { useLiveTicks } from '../lib/market-socket';
import { errorMessage, price, signedPercent, tone } from '../lib/format';
import type { DataSource } from '../lib/types';
import { Panel } from './ui/panel';

interface Ticker { symbol: string; source: string }
interface Quote extends Ticker { price?: number; change_percent?: number | null; timestamp?: string; status: string; error?: string; currency?: string }

function updated(quote?: Quote) {
  if (!quote) return 'Waiting for provider';
  if (quote.status === 'stale') return 'Stale · refresh failed';
  if (quote.status !== 'ok') return quote.error || 'Unavailable';
  return quote.timestamp ? new Date(quote.timestamp).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }) : '—';
}

/** Saved watchlist with polled quotes (60s). Live streaming replaces polling once the market hub lands. */
export function Watchlist({ onSelect }: { onSelect?: (symbol: string) => void }) {
  const [tickers, setTickers] = useState<Ticker[]>([]);
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [sources, setSources] = useState<DataSource[]>([]);
  const [symbol, setSymbol] = useState('');
  const [source, setSource] = useState('yahoo_quotes');
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    const controller = new AbortController();
    async function load() {
      setRefreshing(true);
      try {
        const [watch, feeds] = await Promise.all([api<{ tickers: Ticker[] }>('v1/watchlist', { signal: controller.signal }), api<{ sources: DataSource[] }>('v1/sources', { signal: controller.signal })]);
        if (controller.signal.aborted) return;
        setTickers(watch.tickers); setSources(feeds.sources);
        const result = await api<{ quotes: Quote[] }>('v1/data/quotes', { method: 'POST', body: '{}', signal: controller.signal });
        if (!controller.signal.aborted) { setQuotes(result.quotes); setError(''); }
      } catch (error) {
        if (!controller.signal.aborted) setError(errorMessage(error, 'Market monitor unavailable.'));
      } finally {
        if (!controller.signal.aborted) { setRefreshing(false); timer = setTimeout(load, 60000); }
      }
    }
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision]);

  async function change(item: Ticker, action = 'add') {
    try {
      const result = await api<{ tickers: Ticker[] }>('v1/watchlist', { method: 'POST', body: JSON.stringify({ ...item, action }) });
      setTickers(result.tickers); setSymbol(''); setRevision(value => value + 1);
    } catch (error) { setError(errorMessage(error, 'Unable to save ticker.')); }
  }
  const ticks = useLiveTicks(useMemo(() => [...new Set(tickers.map(item => item.symbol))], [tickers]));
  function add(event: FormEvent) { event.preventDefault(); void change({ symbol, source }); }

  return <Panel className="watchlist" label="Market monitor" title="Watchlist" subtitle={refreshing ? 'Refreshing feeds…' : 'Live via market stream where available · otherwise polled every 60s'}
    actions={<button className="secondary" onClick={() => setRevision(value => value + 1)} disabled={refreshing}>Refresh</button>}>
    <div className="table-scroll">
      <table>
        <thead><tr><th>Symbol</th><th className="text">Feed</th><th>Last</th><th>Chg %</th><th>Updated</th><th><span className="visually-hidden">Actions</span></th></tr></thead>
        <tbody>{tickers.map(item => {
          const polled = quotes.find(value => value.symbol === item.symbol && value.source === item.source);
          const tick = item.source === 'yahoo_quotes' ? ticks.get(item.symbol) : undefined;
          const quote = tick ? { ...polled, symbol: item.symbol, source: item.source, status: 'ok', price: tick.p, change_percent: tick.cp ?? polled?.change_percent, timestamp: tick.t ?? polled?.timestamp } : polled;
          return <tr key={`${item.source}:${item.symbol}`}>
            <td>{onSelect ? <button type="button" className="symbol link-button" onClick={() => onSelect(item.symbol)}>{item.symbol}</button> : <Link className="symbol" href={`/?symbol=${encodeURIComponent(item.symbol)}`}>{item.symbol}</Link>}</td>
            <td className="text muted">{item.source.replaceAll('_', ' ')}</td>
            <td>{price(quote?.price)}{quote?.currency && quote.currency !== 'USD' ? ` ${quote.currency}` : ''}</td>
            <td className={tone(quote?.change_percent)}>{signedPercent(quote?.change_percent)}</td>
            <td className="muted">{updated(quote)}</td>
            <td><button className="remove" aria-label={`Remove ${item.symbol} ${item.source}`} onClick={() => change(item, 'remove')}>×</button></td>
          </tr>;
        })}</tbody>
      </table>
      {!tickers.length && <p className="empty-small">Add a ticker to monitor market prices.</p>}
    </div>
    <details className="watch-settings"><summary>Manage saved tickers</summary>
      <form onSubmit={add}>
        <label>Symbol<input aria-label="Watchlist symbol" value={symbol} required maxLength={20} onChange={e => setSymbol(e.target.value.toUpperCase())} placeholder="AMZN" /></label>
        <label>Feed<select value={source} onChange={e => setSource(e.target.value)}>{sources.filter(value => value.kind === 'quotes').map(value => <option key={value.id} value={value.id} disabled={!value.configured}>{value.label}{!value.configured ? ' · configure API key' : ''}</option>)}</select></label>
        <button className="primary" type="submit">Save ticker</button>
      </form>
    </details>
    {error && <p className="retention negative" role="alert">{error} Displayed prices may be stale.</p>}
  </Panel>;
}
