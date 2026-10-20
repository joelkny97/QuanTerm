"use client";

import Link from 'next/link';
import { FormEvent, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage, percent } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { actionLabel, ago, type NewsItem, type NewsResult } from '../lib/news';
import { ColumnChart } from './research/charts';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';
import { ButtonTabs } from './ui/tabs';

const KINDS = [['all', 'All'], ['news', 'News'], ['social', 'Social']] as const;

export function NewsItemRow({ item, symbol }: { item: NewsItem; symbol?: string }) {
  return <li className={`news-item ${item.direction}`}>
    <div className="news-meta"><span className="subtle-badge">{item.kind}</span> <span>{item.source}</span> · <span>{ago(item.published_at)}</span>
      <span className={`news-sentiment ${item.direction}`} title={`Sentiment ${item.sentiment}`}>{item.direction}</span></div>
    {item.url ? <a className="news-title" href={item.url} target="_blank" rel="noreferrer">{item.title}</a> : <span className="news-title">{item.title}</span>}
    <div className="news-tags">
      {item.tickers.filter(ticker => ticker !== symbol).slice(0, 6).map(ticker => <Link key={ticker} className="chip" href={`/data/news?symbol=${encodeURIComponent(ticker)}`}>${ticker}</Link>)}
      {item.price_action.slice(0, 3).map((action, index) => <span key={index} className="chip action">{actionLabel(action)}</span>)}
      {item.events.map(event => <span key={event} className="chip event">{event.replace('_', ' ')}</span>)}
      {item.industries.slice(0, 2).map(industry => <span key={industry} className="chip">{industry.replace('_', ' ')}</span>)}
    </div>
  </li>;
}

export function NewsPage() {
  const [symbol, setSymbol] = useState('AAPL');
  const [days, setDays] = useState(30);
  const [kind, setKind] = useState<'all' | 'news' | 'social'>('all');
  const [result, setResult] = useState<NewsResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function load(target: string, refresh = false) {
    setBusy(true); setError('');
    try { setResult(await api<NewsResult>(`v1/news/${encodeURIComponent(target)}?days=${days}${refresh ? '&refresh=1' : ''}`)); }
    catch (failure) { setResult(null); setError(errorMessage(failure, 'Unable to load news.')); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) { setSymbol(requested.toUpperCase().slice(0, 20)); void load(requested.toUpperCase().slice(0, 20)); }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const items = result?.items.filter(item => kind === 'all' || item.kind === kind) ?? [];
  const summary = result?.summary;
  return <div className="data-layout">
    <Panel className="data-config" title="News & social" subtitle="Headlines, articles and posts with sentiment, tickers and price action">
      <form className="form-body" onSubmit={(event: FormEvent) => { event.preventDefault(); void load(symbol); }}>
        <label>Symbol<input value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} required disabled={busy} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>
        <label>Window<select aria-label="Window" value={days} onChange={e => setDays(Number(e.target.value))}>{[1, 7, 30, 90, 365].map(value => <option key={value} value={value}>{value === 1 ? 'Last day' : `Last ${value} days`}</option>)}</select></label>
        <p className="fineprint">Google News, Nasdaq, Seeking Alpha, Reddit and StockTwits (plus Unusual Whales with UW_API_TOKEN). Every fetch is stored, so history grows beyond what feeds keep.</p>
        <button className="primary" type="submit" disabled={busy}>{busy ? 'Loading…' : 'Load feed'}<span aria-hidden="true">↗</span></button>
        {result && <button type="button" className="text-button" disabled={busy} onClick={() => void load(symbol, true)}>Refresh now</button>}
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="News request failed">{error}</ErrorBanner>}
      {result && summary ? <>
        <div className="results-heading"><div><span className="section-label">{Object.keys(summary.sources).length} sources{Object.keys(result.status.errors).length ? ` · unavailable: ${Object.keys(result.status.errors).join(', ')}` : ''}</span><h2>{result.symbol} · {summary.count} items</h2></div></div>
        <div className="metrics-grid">
          <KpiTile label="Mentions" value={String(summary.count)} detail={`${summary.news} news · ${summary.social} social`} />
          <KpiTile label="Sentiment" value={summary.sentiment === null ? '—' : summary.sentiment.toFixed(2)} detail="−1 bearish … +1 bullish" tone={summary.sentiment === null ? '' : summary.sentiment > 0.05 ? 'positive' : summary.sentiment < -0.05 ? 'negative' : ''} />
          <KpiTile label="Bullish / bearish" value={`${percent(summary.bullish_share, 0)} / ${percent(summary.bearish_share, 0)}`} detail="Share of items" />
          <KpiTile label="Co-mentioned" value={Object.keys(summary.co_mentions).slice(0, 3).join(' · ') || '—'} detail="Tickers appearing alongside" />
        </div>
        {summary.daily.length > 1 && <Panel title="Mentions per day" subtitle="Items by publication date"><ColumnChart title={`${result.symbol} mentions per day`} categories={summary.daily.map(row => row.date)}
          series={[{ label: 'Bullish', values: summary.daily.map(row => row.bullish), tone: 'up' }, { label: 'Bearish', values: summary.daily.map(row => row.bearish), tone: 'down' }, { label: 'All', values: summary.daily.map(row => row.mentions), tone: 'series2' }]} /></Panel>}
        <div className="two-column">
          <Panel title="Events & industries" subtitle="Tagged from the text">
            <div className="news-tags wrap">{Object.entries(summary.events).map(([key, value]) => <span key={key} className="chip event">{key.replace('_', ' ')} · {value}</span>)}
              {Object.entries(summary.industries).map(([key, value]) => <span key={key} className="chip">{key.replace('_', ' ')} · {value}</span>)}</div>
            <div className="news-tags wrap">{Object.entries(summary.co_mentions).map(([ticker, value]) => <Link key={ticker} className="chip" href={`/data/news?symbol=${ticker}`}>${ticker} · {value}</Link>)}</div>
          </Panel>
          <Panel title="Price action mentioned" subtitle="Moves, strikes and levels in posts and headlines">
            <ul className="plain-list">{summary.price_action.slice(0, 10).map((action, index) => <li key={index}><span className="chip action">{actionLabel(action)}</span> <a className="text-link" href={action.url} target="_blank" rel="noreferrer">{action.title.slice(0, 90)}</a></li>)}</ul>
            {!summary.price_action.length && <p className="empty-small">No price levels or moves mentioned.</p>}
          </Panel>
        </div>
        <Panel title="Feed" subtitle="Newest first" actions={<ButtonTabs label="Item kinds" items={KINDS} active={kind} onSelect={setKind} />}>
          <ul className="news-list">{items.map(item => <NewsItemRow key={item.id} item={item} symbol={result.symbol} />)}</ul>
          {!items.length && <p className="empty-small">No items of this kind in the window.</p>}
          <p className="retention">{result.note}</p>
        </Panel>
      </> : !error && <EmptyState title="What the market is saying.">Headlines, articles and social posts for a stock, with sentiment, tickers mentioned alongside it, price levels traders cite and event tags.</EmptyState>}
    </div>
  </div>;
}

/** Markets home: top market headlines with links, trending tickers and industries. */
export function TopNews() {
  const [data, setData] = useState<{ items: NewsItem[]; trending: Record<string, number>; industries: Record<string, number> } | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { api<{ items: NewsItem[]; trending: Record<string, number>; industries: Record<string, number> }>('v1/news/market?limit=10').then(setData).catch(() => setFailed(true)); }, []);
  return <Panel className="top-news" title="Top news" subtitle="CNBC, MarketWatch, Nasdaq, Seeking Alpha, Google News" actions={<Link className="text-link" href="/data/news">News & social →</Link>}>
    {data ? <>
      {Object.keys(data.trending).length > 0 && <div className="news-tags wrap trending">{Object.entries(data.trending).map(([ticker, count]) => <Link key={ticker} className="chip" href={`/data/news?symbol=${ticker}`}>${ticker} · {count}</Link>)}</div>}
      <ul className="news-list compact">{data.items.map(item => <NewsItemRow key={item.id} item={item} />)}</ul>
    </> : <p className="empty-small">{failed ? 'Headlines are unavailable right now.' : 'Loading headlines…'}</p>}
  </Panel>;
}
