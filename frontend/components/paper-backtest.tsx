"use client";
import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { api } from '../lib/api';
import { downloadJson } from '../lib/download';
import { errorMessage } from '../lib/format';
import { HighchartsChart } from './highcharts-chart';
import { SavedStrategyPicker, type SavedStrategy } from './saved-strategies';
import { ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

type Instrument = { id: string; symbol: string; kind: string; quantity: string };
type Report = {
  manifest: { strategy: string; assumptions: string[] };
  metrics: Record<string, number | null>;
  curves: { timestamps: string[]; equity: number[]; drawdown: number[] };
  orders: { order_id?: string; id?: string; symbol?: string; side: string; quantity: number | string; status: string; reason?: string }[];
  fills: { symbol: string; quantity: number; price: number; fee: number; timestamp: string }[];
};
type Saved = { id: string; strategy: string; created_at: string };
type DatasetSummary = { id: string; symbol: string; row_count: number; source: string };

const SETTING_LABELS: Record<string, string> = {
  lookback: 'Lookback bars', entry: 'Entry z-score', exit: 'Exit z-score', stop: 'Stop z-score',
  initial_cash: 'Strategy starting capital', gross_weight: 'Gross exposure fraction',
  commission_bps: 'Commission bps', slippage_bps: 'Slippage bps', annual_borrow_rate: 'Annual borrow fraction',
};

export function PaperBacktest({ book }: { book: { id: string; instruments: Instrument[]; orders: { instrument_id: string; status: string }[] } }) {
  const [datasets, setDatasets] = useState<DatasetSummary[]>([]);
  const [selected, setSelected] = useState<Record<string, string>>({});
  const [savedStrategy, setSavedStrategy] = useState<SavedStrategy | null>(null);
  const isSingle = savedStrategy?.mode === 'single';
  const [strategy, setStrategy] = useState('orders');
  const [legA, setLegA] = useState('');
  const [legB, setLegB] = useState('');
  const [settings, setSettings] = useState({ lookback: 20, entry: 2, exit: 0.5, stop: 4, initial_cash: 10000, gross_weight: 0.5, commission_bps: 5, slippage_bps: 5, annual_borrow_rate: 0.03 });
  const [job, setJob] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [report, setReport] = useState<Report | null>(null);
  const [runs, setRuns] = useState<Saved[]>([]);

  useEffect(() => {
    let active = true;
    void Promise.all([api<{ datasets: DatasetSummary[] }>('v1/datasets'), api<{ reports: Saved[] }>(`v1/portfolio-books/${book.id}/backtests`)])
      .then(([d, r]) => { if (active) { setDatasets(d.datasets); setRuns(r.reports); } })
      .catch(e => { if (active) setError(errorMessage(e)); });
    return () => { active = false; };
  }, [book.id]);

  useEffect(() => {
    if (!job) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await api<{ status: string; error?: string }>(`v1/paper-jobs/${job}`);
        if (!active) return;
        if (result.status === 'failed') throw new Error(result.error);
        if (result.status === 'cancelled') throw new Error('The paper backtest was cancelled.');
        if (result.status === 'succeeded') {
          const [r, list] = await Promise.all([api<Report>(`v1/paper-runs/${job}`), api<{ reports: Saved[] }>(`v1/portfolio-books/${book.id}/backtests`)]);
          if (active) { setReport(r); setRuns(list.reports); setBusy(false); setJob(''); }
        } else timer = setTimeout(() => void poll(), 700);
      } catch (e) {
        if (active) { setError(errorMessage(e, 'Paper backtest failed.')); setBusy(false); setJob(''); }
      }
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [job, book.id]);

  const activeInstruments = book.instruments.filter(i => !savedStrategy && strategy === 'orders'
    ? Number(i.quantity) > 0 || book.orders.some(o => o.instrument_id === i.id && o.status === 'pending')
    : i.id === legA || (!isSingle && i.id === legB));

  const visibleSettings = Object.entries(settings).filter(([key]) => savedStrategy
    ? ['initial_cash', 'gross_weight', 'commission_bps', 'slippage_bps', ...(!isSingle ? ['annual_borrow_rate'] : [])].includes(key)
    : strategy !== 'orders' || ['commission_bps', 'slippage_bps'].includes(key));

  const drawdown = useMemo(() => report ? report.curves.drawdown.map(v => -v) : [], [report]);

  async function run() {
    setError(''); setBusy(true); setReport(null);
    try {
      const data = await api<{ id: string }>(`v1/portfolio-books/${book.id}/backtests`, {
        method: 'POST',
        body: JSON.stringify({
          config: { ...settings, strategy, leg_a: legA, leg_b: legB, ...(savedStrategy ? { strategy_id: savedStrategy.id } : {}) },
          datasets: Object.fromEntries(activeInstruments.map(i => [i.id, selected[i.id]])),
        }),
      });
      setJob(data.id);
    } catch (e) { setError(errorMessage(e, 'Unable to start paper backtest.')); setBusy(false); }
  }

  const legs: [string, string, (value: string) => void][] = [['Pair leg A', legA, setLegA], ['Pair leg B', legB, setLegB]];

  return <Panel title="Paper trading backtest">
    <form className="book-form" onSubmit={e => { e.preventDefault(); void run(); }}>
      <p className="fineprint">Replay current holdings and pending orders, or research a two-leg pair from a fresh cash balance. Reports are saved separately; your working book stays unchanged. Select daily datasets covering identical dates from <Link href="/data/historical">Historical data</Link>.</p>
      <SavedStrategyPicker value={savedStrategy?.id || ''} onChange={setSavedStrategy} disabled={busy} />
      <label>Paper strategy<select value={strategy} disabled={busy || !!savedStrategy} onChange={e => setStrategy(e.target.value)}><option value="orders">Pending-order replay</option><option value="pair_ratio">Pair log-ratio mean reversion</option><option value="pair_ols">Pair OLS spread mean reversion</option></select></label>
      <Link href={savedStrategy || strategy === 'orders' ? '/strategies' : `/strategies/${strategy}`}>{savedStrategy || strategy === 'orders' ? 'Create or manage strategies →' : 'Strategy documentation →'}</Link>
      {(savedStrategy || strategy !== 'orders') && legs.filter((_, index) => !isSingle || index === 0).map(([label, value, setter]) =>
        <label key={label}>{label}<select required value={value} disabled={busy} onChange={e => setter(e.target.value)}><option value="">Select instrument</option>{book.instruments.filter(i => ['stock', 'etf'].includes(i.kind)).map(i => <option key={i.id} value={i.id}>{i.symbol}</option>)}</select></label>)}
      {activeInstruments.map(i => <label key={i.id}>Dataset for {i.symbol}<select required disabled={busy} value={selected[i.id] || ''} onChange={e => setSelected({ ...selected, [i.id]: e.target.value })}><option value="">Select daily history</option>{datasets.filter(d => d.symbol === i.symbol).map(d => <option key={d.id} value={d.id}>{d.symbol} · {d.source} · {d.row_count} bars · {d.id.slice(0, 6)}</option>)}</select></label>)}
      {visibleSettings.map(([key, value]) => <label key={key}>{SETTING_LABELS[key]}<input type="number" step={key === 'lookback' ? '1' : 'any'} required disabled={busy} value={value} onChange={e => setSettings({ ...settings, [key]: Number(e.target.value) })} /></label>)}
      <button className="primary" disabled={busy || !activeInstruments.length}>{busy ? 'Backtesting…' : 'Run paper backtest'}</button>
      {job && <button type="button" className="secondary" onClick={() => void api(`v1/paper-jobs/${job}/cancel`, { method: 'POST', body: '{}' }).catch(e => setError(errorMessage(e)))}>Cancel paper backtest</button>}
      <p className="fineprint">Daily OHLCV simulation, not exchange depth replay. No partial fills or liquidity model. Order replay uses current cash and all pending orders before the first open. Pair research models synthetic shorts, next-open fills and borrow costs; it does not test cointegration.</p>
    </form>
    {error && <div className="report-block"><ErrorBanner>{error}</ErrorBanner></div>}
    <div className="book-form">
      <label>Saved paper backtest<select disabled={busy} defaultValue="" onChange={e => { if (e.target.value) { setError(''); void api<Report>(`v1/paper-runs/${e.target.value}`).then(setReport).catch(err => setError(errorMessage(err))); } }}><option value="">Choose report</option>{runs.map(r => <option key={r.id} value={r.id}>{r.strategy} · {r.created_at}</option>)}</select></label>
    </div>
    {report && <div className="report-block">
      <div className="results-heading"><h3>Paper backtest report</h3><button className="secondary" onClick={() => downloadJson('paper-backtest.json', report)}>Download paper report</button></div>
      <div className="book-summary">{Object.entries(report.metrics).map(([k, v]) => <div key={k}><span>{k.replaceAll('_', ' ')}</span><strong>{v === null ? '—' : v.toFixed(4)}</strong></div>)}</div>
      <HighchartsChart title="Paper portfolio equity" labels={report.curves.timestamps} series={[{ label: 'Equity', values: report.curves.equity, color: 'series1' }]} />
      <HighchartsChart title="Paper portfolio drawdown" unit="percent" labels={report.curves.timestamps} series={[{ label: 'Drawdown', values: drawdown, color: 'down' }]} />
      <h3>Simulated order book</h3>
      <div className="table-scroll"><table><thead><tr><th>Symbol</th><th>Side</th><th>Quantity</th><th>Status</th><th>Reason</th></tr></thead><tbody>{report.orders.map((o, index) => <tr key={index}><td>{o.symbol}</td><td>{o.side}</td><td>{Math.abs(Number(o.quantity))}</td><td>{o.status}</td><td>{o.reason || '—'}</td></tr>)}</tbody></table></div>
      <details className="assumptions"><summary>Execution assumptions and fill ledger</summary><ul>{report.manifest.assumptions.map(a => <li key={a}>{a}</li>)}</ul><div className="table-scroll"><table><thead><tr><th>Time</th><th>Symbol</th><th>Signed quantity</th><th>Price</th><th>Fee</th></tr></thead><tbody>{report.fills.map((f, index) => <tr key={index}><td>{f.timestamp}</td><td>{f.symbol}</td><td>{f.quantity}</td><td>{f.price.toFixed(4)}</td><td>{f.fee.toFixed(4)}</td></tr>)}</tbody></table></div></details>
    </div>}
  </Panel>;
}
