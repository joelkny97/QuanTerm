"use client";

import { FormEvent, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api } from '../lib/api';
import { DATASET_KEY, EXPORT_FORMATS, INLINE_ROW_LIMIT, type Dataset } from '../lib/dataset';
import { parseMarketData } from '../lib/data';
import { errorMessage, number } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { PRICE_ADJUSTMENTS, type DataSource } from '../lib/types';
import { DataQualityPanel } from './data-quality';
import { StockChart } from './stock-chart';
import { EmptyState, ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

export function MarketDataPage({ mode }: { mode: 'history' | 'live' }) {
  const live = mode === 'live';
  const router = useRouter();
  const [source, setSource] = useState('yahoo_daily');
  const [sources, setSources] = useState<DataSource[]>([]);
  const [interval, setInterval] = useState('1d');
  const [outputsize, setOutputsize] = useState('compact');
  const [functionName, setFunctionName] = useState('TIME_SERIES_DAILY_ADJUSTED');
  const [format, setFormat] = useState('json');
  const [exportAdjustment, setExportAdjustment] = useState('');
  const [refresh, setRefresh] = useState(false);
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
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
    api<{ sources: DataSource[] }>('v1/sources').then(result => setSources(result.sources)).catch(() => {});
    return () => {
      active.current = false;
      if (timer.current) clearTimeout(timer.current);
      abort.current?.abort();
    };
  }, []);

  async function fetchData(ticker: string, repeat: boolean) {
    const controller = new AbortController(); abort.current = controller;
    setBusy(true);
    try {
      const result = await api<Dataset>(`v1/data/${mode}`, {
        method: 'POST', signal: controller.signal,
        body: JSON.stringify({ symbol: ticker, source, interval, ...(!live && { start, end, ...(refresh && { refresh: true }), ...(source === 'alpha_history' && { outputsize, function: functionName }) }) }),
      });
      if (controller.signal.aborted) return;
      setDataset(result); setError('');
    } catch (error) {
      if (!controller.signal.aborted) setError(errorMessage(error, 'Unable to fetch market data.'));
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
  async function useDataset() {
    if (!dataset || !dataset.backtest_ready || error) return;
    try {
      const name = live ? `${dataset.provider} · ${dataset.symbol} · completed daily bars` : `${dataset.provider} · ${dataset.symbol} · ${dataset.start}–${dataset.end}`;
      if (dataset.rows.length > INLINE_ROW_LIMIT) {
        // Long histories stay on the server; the backtest lab sends the saved dataset ID.
        const id = await save();
        sessionStorage.setItem(DATASET_KEY, JSON.stringify({ dataset_id: id, symbol: dataset.symbol, bar_count: dataset.rows.length, name }));
      } else {
        parseMarketData(JSON.stringify(dataset.rows));
        sessionStorage.setItem(DATASET_KEY, JSON.stringify({ rows: dataset.rows, symbol: dataset.symbol, name }));
      }
      stop(); router.push('/backtest');
    } catch (error) { setError(errorMessage(error, 'Unable to transfer data. Download JSON and import it instead.')); }
  }
  async function save() {
    if (!dataset) return null;
    if (dataset.id) return dataset.id;
    const result = await api<{ id: string }>('v1/datasets', { method: 'POST', body: JSON.stringify(dataset) });
    setDataset({ ...dataset, id: result.id });
    return result.id;
  }
  async function download() {
    try {
      const id = await save();
      if (id) window.location.assign(`/api/v1/datasets/${id}/export/${format}${exportAdjustment ? `?adjustment=${exportAdjustment}` : ''}`);
    } catch (error) { setError(errorMessage(error, 'Unable to export dataset.')); }
  }

  return <div className="data-layout">
    <Panel className="data-config" title={live ? 'Watch a symbol' : 'Fetch a dataset'} subtitle={live ? 'Latest daily candle, refreshed every 30s' : 'Download history from configured sources'}>
      <form className="form-body" onSubmit={submit}>
        <label>Data source<select value={source} disabled={busy || watching} onChange={e => { setSource(e.target.value); setDataset(null); }}>{sources.filter(value => value.kind === 'history' && (!live || value.provider === 'yahoo_finance')).map(value => <option key={value.id} value={value.id} disabled={!value.configured}>{value.label}{!value.configured ? ' · key required' : ''}</option>)}{!sources.length && <option value="yahoo_daily">Yahoo historical prices</option>}</select></label>
        {!live && <><label>Interval<select value={interval} disabled={busy} onChange={e => { setInterval(e.target.value); setFunctionName(e.target.value === '1d' ? 'TIME_SERIES_DAILY_ADJUSTED' : e.target.value === '1wk' ? 'TIME_SERIES_WEEKLY' : e.target.value === '1mo' ? 'TIME_SERIES_MONTHLY' : 'TIME_SERIES_INTRADAY'); setDataset(null); }}>{['1d', '1wk', '1mo', '1m', '5m', '15m', '30m', '60m'].map(value => <option key={value}>{value}</option>)}</select></label>{source === 'alpha_history' && <><label>History function<select value={functionName} onChange={e => setFunctionName(e.target.value)}>{['TIME_SERIES_DAILY_ADJUSTED', 'TIME_SERIES_DAILY', 'TIME_SERIES_INTRADAY', 'TIME_SERIES_WEEKLY', 'TIME_SERIES_MONTHLY'].map(value => <option key={value}>{value}</option>)}</select></label><label>Output size<select value={outputsize} onChange={e => setOutputsize(e.target.value)}><option>compact</option><option>full</option></select></label></>}</>}
        <label>Symbol<input value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} required disabled={busy || watching} onChange={e => { setSymbol(e.target.value.toUpperCase()); setDataset(null); }} /></label>
        {!live && <div className="field-pair"><label>Start date<input type="date" required value={start} disabled={busy} onChange={e => { setStart(e.target.value); setDataset(null); }} /></label><label>End date <span>inclusive</span><input type="date" required min={start} value={end} disabled={busy} onChange={e => { setEnd(e.target.value); setDataset(null); }} /></label></div>}
        <p className="fineprint">{live ? 'Refreshes every 30 seconds with one year of daily history. Provider prices may be delayed. This is polling, not a tick stream.' : 'Daily Yahoo history of any length, cached locally so repeat fetches only request new sessions. Splits and dividends are kept; backtests and exports choose how to adjust for them.'}</p>
        {!live && interval === '1d' && source !== 'alpha_history' && <label className="check"><input type="checkbox" checked={refresh} disabled={busy} onChange={e => setRefresh(e.target.checked)} /> Bypass the local cache</label>}
        {watching ? <button type="button" className="secondary" onClick={stop}>Stop updates</button> : <button className="primary" type="submit" disabled={busy}>{busy ? 'Fetching…' : live ? 'Start live updates' : 'Fetch historical data'}<span aria-hidden="true">↗</span></button>}
      </form>
    </Panel>
    <div className="results-column">
      <div role="status" className={`run-progress ${busy || watching ? 'is-running' : ''}`} aria-live="polite">{busy && <span className="spinner" />}{busy ? 'Fetching provider data…' : watching ? 'Live updates active · refresh every 30 seconds' : dataset ? 'Dataset ready to inspect' : 'Choose a symbol to get started.'}</div>
      {error && <ErrorBanner title="Data request failed">{error}{dataset && ' Previous fetch remains visible. Fetch successfully before using it in a backtest.'}</ErrorBanner>}
      {dataset ? <>
        <div className="results-heading"><div><span className="section-label">{dataset.provider}</span><h2>{dataset.symbol} · {dataset.bar_count} {dataset.interval === "1d" ? "completed daily" : dataset.interval} bars</h2></div><div className="export-controls">{dataset.interval === '1d' && <select aria-label="Export prices" value={exportAdjustment} onChange={e => setExportAdjustment(e.target.value)}><option value="">Provider prices</option>{PRICE_ADJUSTMENTS.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select>}<select aria-label="Export format" value={format} onChange={e => setFormat(e.target.value)}>{EXPORT_FORMATS.map(value => <option key={value}>{value}</option>)}</select><button className="secondary" onClick={download}>Download</button><button className="secondary" disabled={!!dataset.id} onClick={() => save().catch(error => setError(errorMessage(error)))}>{dataset.id ? 'Saved' : 'Save snapshot'}</button></div></div>
        {live && dataset.latest && <Panel title="Latest daily candle" subtitle={`Session ${String(dataset.latest.row.timestamp).slice(0, 10)} · may be delayed`} actions={<span className="subtle-badge">{dataset.latest.complete ? 'Completed' : 'Forming · excluded'}</span>}><div className="book-grid"><div><span>Latest close / price</span><strong>{number(dataset.latest.row.close)}</strong></div><div><span>High</span><strong>{number(dataset.latest.row.high)}</strong></div><div><span>Low</span><strong>{number(dataset.latest.row.low)}</strong></div><div><span>Volume</span><strong>{number(dataset.latest.row.volume)}</strong></div></div></Panel>}
        {dataset.rows.length > 0 && <Panel className="chart-panel" title="OHLCV candles" subtitle="USD · candles and traded volume"><StockChart symbol={dataset.symbol} rows={dataset.rows} /></Panel>}
        <DataQualityPanel quality={dataset.quality} actions={dataset.corporate_actions} />
        <Panel title="Backtest dataset" subtitle={dataset.rows.length ? `${String(dataset.rows[0].timestamp).slice(0, 10)} → ${String(dataset.rows.at(-1)!.timestamp).slice(0, 10)}` : 'No completed sessions'} actions={<span className="subtle-badge">{dataset.stale ? 'Cached · provider unavailable' : dataset.cached ? 'From local cache' : `${dataset.excluded_incomplete} incomplete excluded`}</span>}>
          <div className="dataset-action"><p className="fineprint">Fetched {new Date(dataset.fetched_at).toLocaleString()}. Fetch time is not the last trade time. The latest session may be a previous trading day.</p>
            {dataset.validation_error && <p className="error" role="alert">{dataset.validation_error}</p>}
            <button className="primary" disabled={!dataset.backtest_ready || !!error || busy} onClick={() => void useDataset()}>Use in backtest <span aria-hidden="true">→</span></button>
          </div>
          <div className="table-scroll"><table><thead><tr><th>Session</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead><tbody>{dataset.rows.slice(-20).reverse().map(row => <tr key={String(row.timestamp)}><td>{String(row.timestamp).slice(0, 10)}</td><td>{number(row.open)}</td><td>{number(row.high)}</td><td>{number(row.low)}</td><td>{number(row.close)}</td><td>{number(row.volume)}</td></tr>)}</tbody></table></div><p className="retention">Preview: latest 20 completed bars, as the provider sent them. The full dataset is transferred to the backtest lab.</p>
        </Panel>
        <details className="panel assumptions"><summary>Data timing &amp; limitations</summary><ul>{dataset.assumptions.map(value => <li key={value}>{value}</li>)}</ul></details>
      </> : <EmptyState title={live ? 'Current prices, ready for research.' : 'Start with actual market history.'}>{live ? 'Watch the current daily candle while keeping incomplete data out of backtests.' : 'Preview OHLCV data, then send completed bars to the backtest lab.'} Fetches use the Python provider. No synthetic fallback.</EmptyState>}
    </div>
  </div>;
}
