"use client";

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { FormEvent, useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { DATASET_KEY, EXPORT_FORMATS, type Dataset } from '../lib/dataset';
import { errorMessage, number } from '../lib/format';
import type { MarketRow } from '../lib/types';
import { HighchartsChart } from './highcharts-chart';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';
import { ButtonTabs } from './ui/tabs';

type Source = 'file' | 'url' | 'fred' | 'crypto';
interface Catalog { formats: string[]; max_rows: number; fred: { api_key: boolean; popular: { id: string; title: string }[] }; crypto: { available: boolean; exchanges: string[]; timeframes: string[] } }
interface Imported extends Omit<Dataset, 'rows'> { id: string; kind: 'ohlcv' | 'series'; mapping: Record<string, string>; columns: string[]; provenance: Record<string, unknown>; preview: MarketRow[] }
type Saved = { id: string; symbol: string; source: string; kind: string; row_count: number; created_at: string };

const SOURCES = [['file', 'File upload'], ['url', 'URL'], ['fred', 'FRED macro'], ['crypto', 'Crypto exchange']] as const;
const CONNECTOR_SOURCES = new Set(['upload', 'url', 'fred', 'crypto']);
const MAPPING_FIELDS = ['timestamp', 'close', 'open', 'high', 'low', 'volume'] as const;

export function ConnectorsPage() {
  const router = useRouter();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [source, setSource] = useState<Source>('file');
  const [symbol, setSymbol] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState('');
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [series, setSeries] = useState('DGS10');
  const [exchange, setExchange] = useState('coinbase');
  const [pair, setPair] = useState('BTC/USD');
  const [timeframe, setTimeframe] = useState('1d');
  const [start, setStart] = useState('2020-01-01');
  const [end, setEnd] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<Imported | null>(null);
  const [recent, setRecent] = useState<Saved[]>([]);
  const [format, setFormat] = useState('csv');

  async function refresh() {
    const value = await api<{ datasets: Saved[] }>('v1/datasets');
    setRecent(value.datasets.filter(item => CONNECTOR_SOURCES.has(item.source)).slice(0, 12));
  }
  useEffect(() => {
    api<Catalog>('v1/connectors').then(setCatalog).catch(e => setError(errorMessage(e, 'Connector service unavailable.')));
    void refresh().catch(() => {});
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError(''); setResult(null);
    try {
      const cleanMapping = Object.fromEntries(Object.entries(mapping).filter(([, column]) => column));
      let value: Imported;
      if (source === 'file') {
        if (!file) throw new Error('Choose a file.');
        if (file.size > 900_000) throw new Error('Uploads through the browser are limited to 900 KB; use a URL for larger files.');
        const body = new FormData();
        body.append('file', file); body.append('symbol', symbol); body.append('mapping', JSON.stringify(cleanMapping));
        const response = await fetch('/api/v1/connectors/upload', { method: 'POST', body });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Import failed.');
        value = data;
      } else if (source === 'url') {
        value = await api<Imported>('v1/connectors/url', { method: 'POST', body: JSON.stringify({ url, symbol, mapping: cleanMapping }) });
      } else if (source === 'fred') {
        value = await api<Imported>('v1/connectors/fred', { method: 'POST', body: JSON.stringify({ series_id: series, start, end }) });
      } else {
        value = await api<Imported>('v1/connectors/crypto', { method: 'POST', body: JSON.stringify({ exchange, pair, timeframe, start, end }) });
      }
      setResult(value);
      await refresh();
    } catch (e) { setError(errorMessage(e, 'Import failed.')); }
    finally { setBusy(false); }
  }

  async function useInBacktest() {
    if (!result) return;
    try {
      const dataset = await api<Dataset>(`v1/datasets/${result.id}`);
      sessionStorage.setItem(DATASET_KEY, JSON.stringify({ rows: dataset.rows, symbol: dataset.symbol, name: `${dataset.provider} · ${dataset.symbol}` }));
      router.push('/backtest');
    } catch (e) { setError(errorMessage(e)); }
  }

  const series_ = useMemo(() => result ? [{ label: `${result.symbol} close`, values: result.preview.map(row => Number(row.close)), color: 'series1' as const }] : [], [result]);
  const labels = useMemo(() => result ? result.preview.map(row => String(row.timestamp).slice(0, 10)) : [], [result]);
  const needsSymbol = source === 'file' || source === 'url';

  return <div className="data-layout">
    <Panel title="Pull in data" subtitle={catalog ? `Up to ${catalog.max_rows.toLocaleString()} rows per import · saved to the library` : 'Loading connectors…'}>
      <div className="form-body">
        <ButtonTabs label="Connector" items={SOURCES} active={source} onSelect={value => { setSource(value); setResult(null); setError(''); }} disabled={busy} />
        <form className="connector-form" onSubmit={submit}>
          {needsSymbol && <label>Name / symbol<input value={symbol} required maxLength={22} placeholder="e.g. MYFUND or GOLD" onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>}
          {source === 'file' && <label>File <span>{catalog?.formats.join(', ')}</span><input type="file" aria-label="Data file" accept=".csv,.json,.jsonl,.ndjson,.parquet,.pq,.xlsx,.xls" onChange={e => setFile(e.target.files?.[0] ?? null)} /></label>}
          {source === 'url' && <label>Public URL<input type="url" required value={url} placeholder="https://…/prices.csv" onChange={e => setUrl(e.target.value)} /></label>}
          {needsSymbol && <details className="data-details"><summary>Column mapping (optional — detected automatically)</summary><div className="field-pair mapping">
            {MAPPING_FIELDS.map(field => <label key={field}>{field}<input aria-label={`Map ${field}`} value={mapping[field] ?? ''} placeholder={result?.mapping[field] ?? 'auto'} onChange={e => setMapping({ ...mapping, [field]: e.target.value })} /></label>)}
          </div></details>}
          {source === 'fred' && <>
            <label>Series ID<input aria-label="FRED series" value={series} required list="fred-popular" onChange={e => setSeries(e.target.value.toUpperCase())} /></label>
            <datalist id="fred-popular">{catalog?.fred.popular.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</datalist>
            <div className="chips">{catalog?.fred.popular.slice(0, 6).map(item => <button type="button" key={item.id} className={`chip-button ${series === item.id ? 'active' : ''}`} title={item.title} onClick={() => setSeries(item.id)}>{item.id}</button>)}</div>
            {!catalog?.fred.api_key && <p className="fineprint">No FRED_API_KEY on the server: using FRED's keyless CSV endpoint, which can block automated clients. A free key makes this reliable.</p>}
          </>}
          {source === 'crypto' && <>
            {!catalog?.crypto.available && <p className="error">Install the optional ccxt package on the API server to enable exchanges.</p>}
            <div className="field-pair">
              <label>Exchange<select aria-label="Exchange venue" value={exchange} onChange={e => setExchange(e.target.value)}>{catalog?.crypto.exchanges.map(item => <option key={item}>{item}</option>)}</select></label>
              <label>Timeframe<select aria-label="Candle timeframe" value={timeframe} onChange={e => setTimeframe(e.target.value)}>{catalog?.crypto.timeframes.map(item => <option key={item}>{item}</option>)}</select></label>
            </div>
            <label>Pair<input aria-label="Crypto pair" value={pair} required onChange={e => setPair(e.target.value.toUpperCase())} placeholder="BTC/USDT" /></label>
          </>}
          {(source === 'fred' || source === 'crypto') && <div className="field-pair"><label>Start<input type="date" value={start} onChange={e => setStart(e.target.value)} /></label><label>End <span>optional</span><input type="date" value={end} onChange={e => setEnd(e.target.value)} /></label></div>}
          <button className="primary" disabled={busy || (source === 'crypto' && !catalog?.crypto.available)}>{busy ? 'Importing…' : 'Import data'}<span aria-hidden="true">↓</span></button>
        </form>
      </div>
      <div className="panel-heading"><h2>Recent imports</h2></div>
      <ul className="run-list">{recent.map(item => <li key={item.id}><Link href={`/research?symbols=${encodeURIComponent(item.symbol)}&datasets=${item.id}`} className="recent-import"><div><strong>{item.symbol}</strong><span>{item.source} · {item.kind} · {item.row_count} rows</span></div><span className="text-link">Research →</span></Link></li>)}</ul>
      {!recent.length && <p className="empty-small">Imported datasets appear here and in the library.</p>}
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Import failed" onDismiss={() => setError('')}>{error}</ErrorBanner>}
      {result ? <>
        <div className="results-heading"><div><span className="section-label">{result.provider} · {result.kind}</span><h2>{result.symbol} · {result.bar_count.toLocaleString()} rows</h2></div>
          <div className="export-controls">
            <select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{EXPORT_FORMATS.map(value => <option key={value}>{value}</option>)}</select>
            <a className="secondary" href={`/api/v1/datasets/${result.id}/export/${format}`}>Download</a>
            <Link className="secondary" href={`/research?symbols=${encodeURIComponent(result.symbol)}&datasets=${result.id}`}>Open in research</Link>
            <button className="primary" disabled={!result.backtest_ready} title={result.validation_error ?? ''} onClick={() => void useInBacktest()}>Use in backtest</button>
          </div></div>
        <Panel title="Preview" subtitle={`${result.start} → ${result.end}${result.preview.length < result.bar_count ? ` · ${result.preview.length} sampled points` : ''}`}>
          <HighchartsChart title={`${result.symbol} imported series`} labels={labels} series={series_} />
        </Panel>
        <Panel title="Mapping & validation">
          <div className="book-grid">{Object.entries(result.mapping).map(([field, column]) => <div key={field}><span>{field}</span><strong className="mono-small">{column}</strong></div>)}</div>
          {result.validation_error && <p className="retention">{result.validation_error}</p>}
          <div className="table-scroll"><table><thead><tr><th>Timestamp</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead>
            <tbody>{result.preview.slice(-15).reverse().map(row => <tr key={String(row.timestamp)}><td>{String(row.timestamp)}</td><td>{number(row.open, 4)}</td><td>{number(row.high, 4)}</td><td>{number(row.low, 4)}</td><td>{number(row.close, 4)}</td><td>{number(row.volume, 0)}</td></tr>)}</tbody></table></div>
        </Panel>
      </> : <EmptyState title="Bring your own data.">Upload CSV, JSON, Parquet or Excel files, link a public URL, pull FRED macro series or exchange candles. Every import is saved, previewed and ready for research, forecasting and backtests.</EmptyState>}
    </div>
  </div>;
}
