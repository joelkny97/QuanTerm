"use client";


import { FormEvent, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api } from '../lib/api';
import { DATASET_KEY, type Dataset } from '../lib/dataset';
import { parseMarketData } from '../lib/data';
import { StockChart } from './stock-chart';
import { WorkspaceHeader } from './workspace-header';

const number = (value: unknown) => typeof value === 'number' ? value.toLocaleString('en-US', { maximumFractionDigits: 2 }) : '—';

export function MarketDataPage({ mode, embedded = false, onUseDataset }: { mode: 'history' | 'live'; embedded?: boolean; onUseDataset?: (dataset: Dataset) => void }) {
  const Container = embedded ? 'section' : 'main';
  const Heading = embedded ? 'h2' : 'h1';
  const live = mode === 'live';
  const router = useRouter();
  const [source, setSource] = useState('yahoo_daily');
  const [sources, setSources] = useState<{id: string; label: string; kind: string; configured: boolean; provider: string}[]>([]);
  const [interval, setInterval] = useState('1d');
  const [outputsize, setOutputsize] = useState('compact');
  const [functionName, setFunctionName] = useState('TIME_SERIES_DAILY_ADJUSTED');
  const [format, setFormat] = useState('json');
  const [symbol, setSymbol] = useState('AMZN');
  const [start, setStart] = useState('2023-01-01');
  const [end, setEnd] = useState('2025-12-31');
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [busy, setBusy] = useState(false);
  const [watching, setWatching] = useState(false);
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const active = useRef(false);

  function stop() {
    active.current = false;
    if (timer.current) clearTimeout(timer.current);
    abort.current?.abort();
    setWatching(false); setBusy(false);
  }
  useEffect(() => { api<{sources: typeof sources}>('v1/sources').then(result => setSources(result.sources)).catch(() => {}); }, []);
  useEffect(() => () => {
    active.current = false;
    if (timer.current) clearTimeout(timer.current);
    abort.current?.abort();
  }, []);

  async function fetchData(ticker: string, repeat: boolean) {
    const controller = new AbortController(); abort.current = controller;
    setBusy(true);
    try {
      const result = await api<Dataset>(`v1/data/${mode}`, {
        method: 'POST', signal: controller.signal,
        body: JSON.stringify({ symbol: ticker, source, interval, ...(!live && { start, end, outputsize, ...(source === 'alpha_history' && { function: functionName }) }) }),
      });
      if (controller.signal.aborted) return;
      setDataset(result); setError('');
    } catch (error) {
      if (!controller.signal.aborted) setError(error instanceof Error ? error.message : 'Unable to fetch market data.');
    } finally {
      if (!controller.signal.aborted) {
        setBusy(false);
        if (repeat && active.current) timer.current = setTimeout(() => void fetchData(ticker, true), 30000);
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); stop(); setDataset(null); setError('');
    active.current = live; setWatching(live);
    void fetchData(symbol, live);
  }
  function useDataset() {
    if (!dataset || !dataset.backtest_ready || error) return;
    try {
      parseMarketData(JSON.stringify(dataset.rows));
      if (onUseDataset) { stop(); onUseDataset(dataset); return; }
      sessionStorage.setItem(DATASET_KEY, JSON.stringify({
        rows: dataset.rows, symbol: dataset.symbol,
        name: `${dataset.provider} · ${dataset.symbol} · ${dataset.start}–${dataset.end}`,
      }));
      stop(); router.push('/');
    } catch (error) { setError(error instanceof Error ? error.message : 'Unable to transfer data. Download JSON and import it instead.'); }
  }
  async function save() {
    if (!dataset) return null;
    if (dataset.id) return dataset.id;
    const result = await api<{id: string}>('v1/datasets', { method: 'POST', body: JSON.stringify(dataset) });
    setDataset({ ...dataset, id: result.id });
    return result.id;
  }
  async function download() {
    try {
      const id = await save();
      if (id) window.location.assign(`/api/v1/datasets/${id}/export/${format}`);
    } catch (error) { setError(error instanceof Error ? error.message : 'Unable to export dataset.'); }
  }

  return <>{!embedded && <WorkspaceHeader />}<Container aria-label={embedded ? "Live daily data" : undefined}>
    <div className="page-heading"><div><span className="eyebrow">MARKET DATA</span><Heading>{live ? 'Live data' : 'Historical data'}</Heading><p>{live ? 'Monitor the latest daily candle and refresh your backtest dataset.' : 'Download market history from your configured data sources.'}</p></div><span className="scope-tag">US equities · Daily</span></div>
    <div className="data-layout">
      <section className="panel data-config"><div className="panel-heading"><h2>{live ? 'Watch a symbol' : 'Fetch a dataset'}</h2><span className="subtle-badge">Provider data</span></div>
        <form className="form-body" onSubmit={submit}>
          <label>Data source<select value={source} disabled={busy || watching} onChange={e => { setSource(e.target.value); setDataset(null); }}>{sources.filter(value => value.kind === 'history' && (!live || value.provider === 'yahoo_finance')).map(value => <option key={value.id} value={value.id} disabled={!value.configured}>{value.label}{!value.configured ? ' · key required' : ''}</option>)}{!sources.length && <option value="yahoo_daily">Yahoo historical prices</option>}</select></label>
          {!live && <><label>Interval<select value={interval} disabled={busy} onChange={e => { setInterval(e.target.value); setFunctionName(e.target.value === '1d' ? 'TIME_SERIES_DAILY_ADJUSTED' : e.target.value === '1wk' ? 'TIME_SERIES_WEEKLY' : e.target.value === '1mo' ? 'TIME_SERIES_MONTHLY' : 'TIME_SERIES_INTRADAY'); setDataset(null); }}>{['1d', '1wk', '1mo', '1m', '5m', '15m', '30m', '60m'].map(value => <option key={value}>{value}</option>)}</select></label>{source === 'alpha_history' && <><label>History function<select value={functionName} onChange={e => setFunctionName(e.target.value)}>{['TIME_SERIES_DAILY_ADJUSTED', 'TIME_SERIES_DAILY', 'TIME_SERIES_INTRADAY', 'TIME_SERIES_WEEKLY', 'TIME_SERIES_MONTHLY'].map(value => <option key={value}>{value}</option>)}</select></label><label>Output size<select value={outputsize} onChange={e => setOutputsize(e.target.value)}><option>compact</option><option>full</option></select></label></>}</>}
          <label>Symbol<input value={symbol} pattern="[A-Za-z][A-Za-z0-9.\-]*" maxLength={20} required disabled={busy || watching} onChange={e => { setSymbol(e.target.value.toUpperCase()); setDataset(null); }} /></label>
          {!live && <><label>Start date<input type="date" required value={start} disabled={busy} onChange={e => { setStart(e.target.value); setDataset(null); }} /></label><label>End date <span>inclusive</span><input type="date" required min={start} value={end} disabled={busy} onChange={e => { setEnd(e.target.value); setDataset(null); }} /></label></>}
          <p className="fineprint">{live ? 'Refreshes every 30 seconds with one year of daily history. Provider prices may be delayed. This is polling, not a tick stream.' : 'Up to 2,000 daily bars across 2,800 calendar days. Split and dividend information is retained.'}</p>
          {watching ? <button type="button" className="secondary" onClick={stop}>Stop updates</button> : <button className="primary" type="submit" disabled={busy}>{busy ? 'Fetching…' : live ? 'Start live updates' : 'Fetch historical data'}<span aria-hidden="true">↗</span></button>}
        </form>
      </section>
      <div className="results-column">
        <div role="status" className="run-progress" aria-live="polite">{busy ? 'Fetching provider data…' : watching ? 'Live updates active · refresh every 30 seconds' : dataset ? 'Dataset ready to inspect' : 'Choose a symbol to get started.'}</div>
        {error && <div className="error-banner" role="alert"><strong>Data request failed</strong><span>{error}</span>{dataset && <span>Previous fetch remains visible. Fetch successfully before using it in a backtest.</span>}</div>}
        {dataset ? <>
          <div className="results-heading"><div><span className="section-label">{dataset.provider.toUpperCase()}</span><h2>{dataset.symbol} · {dataset.bar_count} {dataset.interval === "1d" ? "completed daily" : dataset.interval} bars</h2></div><div className="export-controls"><select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{['json', 'csv', 'jsonl', 'parquet', 'sqlite'].map(value => <option key={value}>{value}</option>)}</select><button className="secondary" onClick={download}>Download</button><button className="secondary" disabled={!!dataset.id} onClick={() => save().catch(error => setError(String(error)))}>{dataset.id ? 'Saved' : 'Save snapshot'}</button></div></div>
          {live && <section className="panel"><div className="panel-heading"><div><h2>Latest daily candle</h2><p>Session {String(dataset.latest.row.timestamp).slice(0, 10)} · may be delayed</p></div><span className="subtle-badge">{dataset.latest.complete ? 'Completed' : 'Forming · excluded'}</span></div><div className="book-grid"><div><span>Latest close / price</span><strong>{number(dataset.latest.row.close)}</strong></div><div><span>High</span><strong>{number(dataset.latest.row.high)}</strong></div><div><span>Low</span><strong>{number(dataset.latest.row.low)}</strong></div><div><span>Volume</span><strong>{number(dataset.latest.row.volume)}</strong></div></div></section>}
          {dataset.rows.length > 0 && <section className="panel chart-panel"><div className="panel-heading"><div><h2>OHLCV candles</h2><p>USD · candles and traded volume</p></div></div><StockChart symbol={dataset.symbol} rows={dataset.rows} /></section>}
          <section className="panel"><div className="panel-heading"><div><h2>Backtest dataset</h2><p>{dataset.rows.length ? `${String(dataset.rows[0].timestamp).slice(0, 10)} → ${String(dataset.rows.at(-1)!.timestamp).slice(0, 10)}` : 'No completed sessions'}</p></div><span className="subtle-badge">{dataset.excluded_incomplete} incomplete excluded</span></div>
            <div className="dataset-action"><p className="fineprint">Fetched {new Date(dataset.fetched_at).toLocaleString()}. Fetch time is not the last trade time. The latest session may be a previous trading day.</p>
              {dataset.validation_error && <p className="error" role="alert">{dataset.validation_error}</p>}
              <button className="primary" disabled={!dataset.backtest_ready || !!error || busy} onClick={useDataset}>Use in backtest <span aria-hidden="true">→</span></button>
            </div>
            <div className="table-scroll"><table><thead><tr><th>Session</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead><tbody>{dataset.rows.slice(-20).reverse().map(row => <tr key={String(row.timestamp)}><td>{String(row.timestamp).slice(0, 10)}</td><td>{number(row.open)}</td><td>{number(row.high)}</td><td>{number(row.low)}</td><td>{number(row.close)}</td><td>{number(row.volume)}</td></tr>)}</tbody></table></div><p className="retention">Preview: latest 20 completed bars. The full dataset is transferred to Strategy lab.</p>
          </section>
          <details className="panel assumptions"><summary>Data timing &amp; limitations</summary><ul>{dataset.assumptions.map(value => <li key={value}>{value}</li>)}</ul></details>
        </> : <section className="panel empty-results"><h3>{live ? 'Current prices, ready for research.' : 'Start with actual market history.'}</h3><p>{live ? 'Watch the current daily candle while keeping incomplete data out of backtests.' : 'Preview OHLCV data, then send completed bars to Strategy lab.'}<br />Fetches use the Python provider. No synthetic fallback.</p></section>}
      </div>
    </div>
  </Container></>;
}
