"use client";

import { useEffect, useRef, useState } from 'react';
import { api, pause } from '../../lib/api';
import { downloadJson } from '../../lib/download';
import { errorMessage, percent, tone } from '../../lib/format';
import { parseWeights, type FrontierCatalog, type FrontierPortfolio, type FrontierPortfolioKey, type FrontierResult, type Instrument } from '../../lib/research';
import type { Job } from '../../lib/types';
import { EmptyState, ErrorBanner, KpiTile } from '../ui/feedback';
import { JobProgress } from '../ui/job-progress';
import { Panel } from '../ui/panel';
import { FrontierChart } from './frontier-chart';

type FrontierJob = Job & { result?: FrontierResult | null };
const ORDER: FrontierPortfolioKey[] = ['max_sharpe', 'min_variance', 'equal_weight', 'best_random', 'current'];
const ESTIMATORS: Record<string, string> = { shrunk: 'Shrunk (James–Stein)', historical: 'Historical mean', ledoit_wolf: 'Ledoit–Wolf shrinkage', sample: 'Sample covariance' };
const ratio = (value: number | null | undefined) => value === null || value === undefined || !Number.isFinite(value) ? '—' : value.toFixed(2);

/** Current weights as editable text: "AAPL 25%, MSFT 75%". */
function weightsText(weights?: Record<string, number>) {
  return Object.entries(weights ?? {}).map(([symbol, weight]) => `${symbol}:${Number((weight * 100).toFixed(2))}%`).join(', ');
}
function readWeights(text: string): Record<string, number> | undefined {
  const parsed = parseWeights(text.replace(/\s+/g, '').replace(/(-?[\d.]+)%/g, (_, n: string) => String(Number(n) / 100)));
  return parsed && Object.keys(parsed).length ? parsed : undefined;
}

export function FrontierLab({ instruments, start, end, initialWeights }: { instruments: Instrument[]; start: string; end: string; initialWeights?: Record<string, number> }) {
  const [catalog, setCatalog] = useState<FrontierCatalog | null>(null);
  const [simulations, setSimulations] = useState(5000);
  const [allowShort, setAllowShort] = useState(false);
  const [maxWeight, setMaxWeight] = useState(100);
  const [minWeight, setMinWeight] = useState(-50);
  const [riskFree, setRiskFree] = useState(4);
  const [holdout, setHoldout] = useState(25);
  const [returns, setReturns] = useState('shrunk');
  const [covariance, setCovariance] = useState('ledoit_wolf');
  const [current, setCurrent] = useState(() => weightsText(initialWeights));
  const [job, setJob] = useState<FrontierJob | null>(null);
  const [result, setResult] = useState<FrontierResult | null>(null);
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const busy = job?.status === 'queued' || job?.status === 'running';
  const tooFew = instruments.length < 2;

  useEffect(() => {
    api<FrontierCatalog>('v1/research/frontier/catalog').then(setCatalog).catch(e => setError(errorMessage(e, 'Frontier optimizer unavailable.')));
    return () => abort.current?.abort();
  }, []);
  useEffect(() => { if (initialWeights) setCurrent(weightsText(initialWeights)); }, [initialWeights]);

  async function run() {
    abort.current?.abort();
    const controller = new AbortController(); abort.current = controller;
    setError(''); setResult(null);
    const symbols = new Set(instruments.map(item => item.symbol));
    const weights = readWeights(current);
    const outside = Object.keys(weights ?? {}).filter(symbol => !symbols.has(symbol));
    if (current.trim() && !weights) { setError('Write current weights as SYMBOL:weight pairs, e.g. AAPL:40%, MSFT:60%.'); return; }
    if (outside.length) { setError(`Your weights name ${outside.join(', ')}, which ${outside.length > 1 ? 'are' : 'is'} not in the instruments.`); return; }
    const body = {
      instruments, start, end, simulations, allow_short: allowShort, max_weight: maxWeight / 100, ...(allowShort ? { min_weight: minWeight / 100 } : {}),
      risk_free: riskFree / 100, holdout_fraction: holdout / 100, returns, covariance, ...(weights ? { current_weights: weights } : {}),
    };
    try {
      const submitted = await api<FrontierJob>('v1/research/frontier', { method: 'POST', body: JSON.stringify(body), signal: controller.signal });
      setJob(submitted);
      for (let attempt = 0; attempt < 600; attempt++) {
        await pause(attempt < 10 ? 250 : 700, controller.signal);
        const latest = await api<FrontierJob>(`v1/research/jobs/${submitted.id}`, { signal: controller.signal });
        setJob(latest);
        if (latest.status === 'succeeded') { setResult(latest.result ?? null); return; }
        if (latest.status === 'failed') throw new Error(latest.error || 'Frontier optimization failed.');
        if (latest.status === 'cancelled') throw new Error('The frontier job was cancelled.');
      }
      throw new Error('The frontier job is still running; check the jobs tray.');
    } catch (e) { if (!controller.signal.aborted) setError(errorMessage(e, 'Frontier optimization failed.')); }
  }

  const ports = result ? ORDER.filter(key => result.portfolios[key]).map(key => [key, result.portfolios[key] as FrontierPortfolio] as const) : [];
  const best = result?.portfolios.max_sharpe;
  return <>
    {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
    <Panel title="Frontier optimizer" subtitle="Random portfolios, the efficient frontier and the maximum-Sharpe mix of your instruments">
      <div className="book-form frontier-form">
        <label>Random portfolios<input aria-label="Random portfolios" type="number" min={catalog?.simulations.min ?? 100} max={catalog?.simulations.max ?? 20000} step={500} value={simulations} onChange={e => setSimulations(Number(e.target.value))} /></label>
        <label>Risk-free rate <span>%</span><input aria-label="Risk-free rate" type="number" min={0} max={20} step={0.25} value={riskFree} onChange={e => setRiskFree(Number(e.target.value))} /></label>
        <label>Max weight <span>%</span><input aria-label="Max weight" type="number" min={1} max={100} value={maxWeight} onChange={e => setMaxWeight(Number(e.target.value))} /></label>
        <label className="check"><input type="checkbox" checked={allowShort} onChange={e => setAllowShort(e.target.checked)} />Allow shorts</label>
        {allowShort && <label>Min weight <span>%</span><input aria-label="Min weight" type="number" min={-100} max={0} value={minWeight} onChange={e => setMinWeight(Number(e.target.value))} /></label>}
        <label>Holdout <span>% of sessions</span><input aria-label="Holdout share" type="number" min={0} max={50} step={5} value={holdout} onChange={e => setHoldout(Number(e.target.value))} /></label>
        <label>Expected returns<select aria-label="Return estimator" value={returns} onChange={e => setReturns(e.target.value)}>{(catalog?.returns ?? ['shrunk', 'historical']).map(key => <option key={key} value={key}>{ESTIMATORS[key] ?? key}</option>)}</select></label>
        <label>Covariance<select aria-label="Covariance estimator" value={covariance} onChange={e => setCovariance(e.target.value)}>{(catalog?.covariance ?? ['ledoit_wolf', 'sample']).map(key => <option key={key} value={key}>{ESTIMATORS[key] ?? key}</option>)}</select></label>
        <label className="frontier-current">Your portfolio <span>optional, to compare</span><input aria-label="Your portfolio weights" placeholder="AAPL:40%, MSFT:60%" value={current} onChange={e => setCurrent(e.target.value)} /></label>
      </div>
      {tooFew && <p className="fineprint negative">Add at least two instruments (up to {catalog?.max_universe ?? 30}).</p>}
    </Panel>
    <div className="results-heading">
      <div className="order-actions">
        <button type="button" className="primary" disabled={busy || tooFew} onClick={() => void run()}>{busy ? 'Optimizing…' : 'Run frontier'}</button>
        {busy && job && <button type="button" className="secondary" onClick={() => void api(`v1/research/jobs/${job.id}/cancel`, { method: 'POST', body: '{}' }).catch(e => setError(errorMessage(e)))}>Cancel</button>}
        {job && <JobProgress job={job} />}
      </div>
      {result && <button type="button" className="secondary" onClick={() => downloadJson(`frontier-${result.universe.join('-').slice(0, 40)}.json`, { window: result.window, settings: result.settings, portfolios: result.portfolios })}>Export weights</button>}
    </div>
    {result && best ? <>
      <div className="metrics-grid">
        <KpiTile label="Max-Sharpe ratio" value={ratio(best.sharpe)} detail={`${percent(best.expected_return, 1)} return · ${percent(best.volatility, 1)} vol`} />
        <KpiTile label="Min-variance vol" value={percent(result.portfolios.min_variance.volatility, 1)} detail={`${percent(result.portfolios.min_variance.expected_return, 1)} expected return`} />
        <KpiTile label="Best random Sharpe" value={ratio(result.portfolios.best_random.sharpe)} detail={`of ${result.random.count.toLocaleString()} draws · optimizer ${ratio(best.sharpe)}`} />
        <KpiTile label="Holdout Sharpe" value={ratio(best.holdout?.sharpe)} tone={tone(best.holdout?.sharpe)}
          detail={best.holdout ? `max-Sharpe · equal weight ${ratio(result.portfolios.equal_weight.holdout?.sharpe)}` : 'no holdout'} />
      </div>
      {result.notes.length > 0 && <ul className="frontier-notes" role="note">{result.notes.map(note => <li key={note}>{note}</li>)}</ul>}
      <Panel title="Risk vs return" subtitle={`${result.random.plotted.toLocaleString()} of ${result.random.count.toLocaleString()} random portfolios shown · colour is Sharpe · drag to zoom`}>
        <FrontierChart result={result} />
      </Panel>
      <Panel title="Portfolios" subtitle={`Estimated on ${result.window.estimation[0]} → ${result.window.estimation[1]}${result.window.holdout ? ` · held out ${result.window.holdout[0]} → ${result.window.holdout[1]}` : ''}`}>
        <div className="table-scroll"><table className="frontier-table">
          <thead><tr><th>Portfolio</th><th>Expected return</th><th>Volatility</th><th>Sharpe</th><th>Holdout return <span>annual</span></th><th>Holdout vol</th><th>Holdout Sharpe</th><th>Holdout max DD</th></tr></thead>
          <tbody>{ports.map(([key, item]) => <tr key={key}><td>{item.label}</td><td>{percent(item.expected_return, 1)}</td><td>{percent(item.volatility, 1)}</td><td>{ratio(item.sharpe)}</td>
            <td className={tone(item.holdout?.annual_return)}>{percent(item.holdout?.annual_return, 1)}</td><td>{percent(item.holdout?.volatility, 1)}</td>
            <td className={tone(item.holdout?.sharpe)}>{ratio(item.holdout?.sharpe)}</td><td>{percent(item.holdout?.max_drawdown, 1)}</td></tr>)}</tbody>
        </table></div>
      </Panel>
      <Panel title="Weights" subtitle="Share of capital; risk share (contribution to volatility) underneath">
        <div className="table-scroll"><table className="frontier-table">
          <thead><tr><th>Symbol</th>{ports.map(([key, item]) => <th key={key}>{item.label}</th>)}</tr></thead>
          <tbody>{result.universe.map(symbol => <tr key={symbol}><td>{symbol}</td>{ports.map(([key, item]) => {
            const weight = item.weights[symbol];
            return <td key={key} className={weight && weight < 0 ? 'negative' : ''}>{weight ? percent(weight, 1) : '—'}{weight ? <small className="frontier-risk">risk {percent(item.risk_share[symbol], 0)}</small> : null}</td>;
          })}</tr>)}</tbody>
        </table></div>
      </Panel>
      <Panel title="Inputs" subtitle={`${ESTIMATORS[result.settings.returns]} · ${ESTIMATORS[result.settings.covariance]} · ${result.window.sessions} sessions`}>
        <div className="table-scroll"><table className="frontier-table">
          <thead><tr><th>Asset</th><th>Expected return</th><th>Volatility</th><th>Sharpe</th><th>Last bar</th><th>Data</th></tr></thead>
          <tbody>{result.assets.map((asset, index) => { const source = result.provenance[index]; return <tr key={asset.symbol}><td>{asset.symbol}</td>
            <td className={tone(asset.expected_return)}>{percent(asset.expected_return, 1)}</td><td>{percent(asset.volatility, 1)}</td><td>{ratio(asset.sharpe)}</td>
            <td>{source?.last ?? '—'}</td><td className="text">{source ? `${source.source}${source.refreshed ? ' · refetched' : ''}${source.stale ? ' · not fresh' : ''}` : '—'}</td></tr>; })}</tbody>
        </table></div>
        <p className="fineprint frontier-footnote">Means shrunk {percent(result.estimates.mean_shrinkage, 0)} toward their average; covariance shrunk {percent(result.estimates.covariance_shrinkage, 0)} toward a constant-variance target. Risk-free {percent(result.settings.risk_free, 2)}; weights {percent(result.settings.min_weight, 0)} to {percent(result.settings.max_weight, 0)}, fully invested. Holdout weights are held constant and rebalanced daily, without costs — use the portfolio backtest for schedules and fees.</p>
      </Panel>
    </> : !busy && <EmptyState title="Map the risk and return of your instruments.">
      Scores thousands of random weightings by Sharpe ratio, then solves the efficient frontier and the maximum-Sharpe portfolio — and checks how each held up on data the estimates never saw.
    </EmptyState>}
  </>;
}
