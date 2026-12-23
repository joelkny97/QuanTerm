"use client";

import { useEffect, useMemo, useRef, useState } from 'react';
import { api, pause } from '../../lib/api';
import { errorMessage, money, percent, tone } from '../../lib/format';
import { isSymbol } from '../../lib/nav';
import type { Job } from '../../lib/types';
import { HighchartsChart } from '../highcharts-chart';
import { ColumnChart } from '../research/charts';
import { EmptyState, ErrorBanner, KpiTile } from '../ui/feedback';
import { JobProgress } from '../ui/job-progress';
import { Panel } from '../ui/panel';
import { ButtonTabs } from '../ui/tabs';
import { FanChart } from './fan-chart';

type Tool = 'projection' | 'forecast' | 'replay' | 'shock';
type Choice = { key: string; label: string };
interface Catalog { projection_methods: string[]; simulation?: { models: Choice[]; drifts: Choice[]; volatilities: Choice[] }; models: { key: string; label: string; params: { name: string; default: number; min: number; max: number }[] }[]; episodes: { key: string; label: string; start: string; end: string }[]; asset_classes: string[] }
interface Listing { id: string; type: Tool | 'simulation'; subject: string; created_at: string; headline: Record<string, number | string | null> }
type Result = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any -- documents vary by tool
type Option = { id: string; label: string };

const TOOLS = [['projection', 'Strategy projection'], ['forecast', 'Price forecast'], ['replay', 'Crisis replay'], ['shock', 'Portfolio shock']] as const;
const METHOD_LABELS: Record<string, string> = { block_bootstrap: 'Block bootstrap (keeps volatility clusters)', bootstrap: 'i.i.d. bootstrap', student_t: 'Student-t fit', gbm: 'Geometric Brownian motion (lognormal)' };
const fixed = (value: number | null | undefined, digits = 2) => value === null || value === undefined ? '—' : value.toFixed(digits);
const MC = 'mc:'; // Model-select prefix for Monte Carlo simulation models
const histogramLabels = (edges: (number | null)[]) => edges.slice(0, -1).map(edge => `${((edge ?? 0) * 100).toFixed(0)}%`);

function ProjectionView({ result }: { result: Result }) {
  const steps = useMemo(() => Array.from({ length: result.horizon }, (_, i) => `+${i + 1}`), [result]);
  const bands = useMemo(() => [{ label: '5–95%', low: result.fan['5'], high: result.fan['95'], opacity: 0.18 }, { label: '25–75%', low: result.fan['25'], high: result.fan['75'], opacity: 0.35 }], [result]);
  return <>
    <div className="metrics-grid">
      <KpiTile label="Median outcome" value={percent(result.final.median)} tone={tone(result.final.median)} detail={`${result.horizon} days · ${result.paths.toLocaleString()} paths`} />
      <KpiTile label="Probability of loss" value={percent(result.final.p_loss, 1)} detail={`Mean ${percent(result.final.mean)}`} />
      <KpiTile label="VaR / CVaR 95%" value={`${percent(result.final.var95)} / ${percent(result.final.cvar95)}`} detail={`99%: ${percent(result.final.var99)} / ${percent(result.final.cvar99)}`} tone="negative" />
      <KpiTile label="Max drawdown (median)" value={percent(result.drawdown.median)} detail={`P(DD ≥ ${percent(result.drawdown.threshold, 0)}) = ${percent(result.drawdown.p_exceed, 1)} · p95 ${percent(result.drawdown.p95)}`} />
    </div>
    <Panel title="Projected equity" subtitle={`${result.subject} · ${METHOD_LABELS[result.method] ?? result.method} on ${result.sample_days} realized days · sample Sharpe ${fixed(result.sample.sharpe)}`}>
      <FanChart title={`${result.subject} projected equity`} labels={steps} median={result.fan['50']} bands={bands} unit="multiple" />
    </Panel>
    <div className="research-grid">
      <Panel title="Outcome distribution"><ColumnChart title="Projected return distribution" categories={histogramLabels(result.final.histogram.edges)} series={[{ label: 'Paths', values: result.final.histogram.counts, tone: 'series1' }]} /></Panel>
      <Panel title="Max drawdown distribution"><ColumnChart title="Projected drawdown distribution" categories={histogramLabels(result.drawdown.histogram.edges)} series={[{ label: 'Paths', values: result.drawdown.histogram.counts, tone: 'down' }]} /></Panel>
    </div>
  </>;
}

function ForecastView({ result }: { result: Result }) {
  const labels = useMemo(() => [...result.history.timestamps, ...result.forecast.timestamps], [result]);
  const bands = useMemo(() => [{ label: '95% interval', low: result.forecast.lo95, high: result.forecast.hi95, opacity: 0.18 }, { label: '80% interval', low: result.forecast.lo80, high: result.forecast.hi80, opacity: 0.35 }], [result]);
  const accuracy = result.accuracy;
  return <>
    <div className="metrics-grid">
      <KpiTile label={`Median in ${result.horizon} bars`} value={money(result.forecast.median.at(-1))} detail={`${percent(result.expected_return)} vs last ${money(result.last_close)}`} tone={tone(result.expected_return)} />
      <KpiTile label="95% range" value={`${money(result.forecast.lo95.at(-1))} – ${money(result.forecast.hi95.at(-1))}`} detail={result.label} />
      <KpiTile label="Relative MAE vs random walk" value={fixed(accuracy?.relative_mae)} detail={accuracy ? `${accuracy.origins} backtest origins · < 1 beats the benchmark` : 'Backtest origins disabled'} tone={accuracy?.relative_mae !== undefined && accuracy?.relative_mae !== null ? (accuracy.relative_mae < 1 ? 'positive' : 'negative') : ''} />
      <KpiTile label="Interval coverage" value={accuracy ? `${percent(accuracy.coverage80, 0)} / ${percent(accuracy.coverage95, 0)}` : '—'} detail={accuracy ? `80% / 95% targets · direction hit ${percent(accuracy.directional_accuracy, 0)}` : ''} />
    </div>
    <Panel title={`${result.subject} forecast`} subtitle={`${result.label} · ${result.horizon} bars ahead`}>
      <FanChart title={`${result.subject} price forecast`} labels={labels} history={result.history.close} median={result.forecast.median} bands={bands} />
    </Panel>
    {accuracy && <Panel title="Rolling-origin backtest" subtitle={`MAE ${fixed(accuracy.mae)} vs naive ${fixed(accuracy.naive_mae)} · MAPE ${percent(accuracy.mape)}`}>
      <div className="table-scroll"><table><thead><tr><th>Origin</th><th>Start</th><th>Forecast</th><th>Naive</th><th>Actual</th><th>In 80%</th><th>In 95%</th></tr></thead>
        <tbody>{accuracy.rows.map((row: Result) => <tr key={row.origin}><td>{row.origin}</td><td>{fixed(row.start)}</td><td>{fixed(row.forecast)}</td><td>{fixed(row.naive)}</td><td>{fixed(row.actual)}</td><td>{row.in80 ? '✓' : '·'}</td><td>{row.in95 ? '✓' : '·'}</td></tr>)}</tbody></table></div>
    </Panel>}
  </>;
}

const PARAM_LABELS: Record<string, string> = { degrees_of_freedom: 'Degrees of freedom', intensity: 'Jumps per year', jump_mean: 'Mean jump (log)', jump_std: 'Jump spread (log)',
  diffusion_sigma: 'Diffusion volatility', jumps: 'Jumps found', alpha: 'α (shock)', beta: 'β (memory)', persistence: 'Persistence α+β', current_sigma: 'Volatility today',
  long_run_sigma: 'Long-run volatility', half_life: 'Half-life (days)', omega: 'ω', block: 'Mean block (days)' };
const PERCENT_PARAMS = new Set(['jump_mean', 'jump_std', 'diffusion_sigma', 'current_sigma', 'long_run_sigma']);

function SimulationView({ result }: { result: Result }) {
  const labels = useMemo(() => [...result.history.timestamps, ...result.fan.timestamps], [result]);
  const bands = useMemo(() => [{ label: '5–95%', low: result.fan['5'], high: result.fan['95'], opacity: 0.14 }, { label: '10–90%', low: result.fan['10'], high: result.fan['90'], opacity: 0.2 },
    { label: '25–75%', low: result.fan['25'], high: result.fan['75'], opacity: 0.32 }], [result]);
  const est = result.estimates, term = result.terminal, cal = result.calibration;
  const last = result.last_close as number;
  const params = Object.entries(est.model_params ?? {}).filter(([, value]) => value !== null && value !== undefined);
  return <>
    <div className="metrics-grid">
      <KpiTile label={`Median in ${result.horizon} days`} value={money(term.price_percentiles['50'])} detail={`${percent(term.median)} vs last ${money(last)}`} tone={tone(term.median)} />
      <KpiTile label="Probability of a gain" value={percent(term.p_up, 1)} detail={`Expected price ${money(term.expected_price)}`} />
      <KpiTile label="90% range" value={`${percent(term.percentiles['5'], 0)} to ${percent(term.percentiles['95'], 0)}`} detail={`${money(term.price_percentiles['5'])} – ${money(term.price_percentiles['95'])}`} />
      <KpiTile label="VaR 95%" value={percent(term.var95, 1)} detail={`CVaR ${percent(term.cvar95, 1)} · drawdown median ${percent(result.drawdown.median, 0)}, p95 ${percent(result.drawdown.p95, 0)}`} tone="negative" />
    </div>
    {result.notes?.length > 0 && <ul className="frontier-notes" role="note">{result.notes.map((note: string) => <li key={note}>{note}</li>)}</ul>}
    <Panel title={`${result.subject} simulated paths`} subtitle={`${result.label} · ${result.paths.toLocaleString()} paths · μ ${percent(est.mu, 1)} (${est.drift_label.toLowerCase()}) · σ ${percent(est.sigma, 1)} (${est.volatility_label})`}>
      <FanChart title={`${result.subject} Monte Carlo price paths`} labels={labels} history={result.history.close} median={result.fan['50']} mean={result.fan.mean} bands={bands} paths={result.sample_paths} />
    </Panel>
    <div className="research-grid">
      <Panel title="Estimated from history" subtitle={`${est.sessions} daily log returns · ${fixed(est.years, 1)} years to ${result.as_of}`}>
        <div className="table-scroll"><table className="frontier-table"><tbody>
          <tr><td>Expected return μ (annual)<small className="frontier-risk">{est.drift_label}; historical {percent(est.historical_mu, 1)}</small></td><td>{percent(est.mu, 2)}</td></tr>
          <tr><td>Log drift μ − σ²/2<small className="frontier-risk">median growth rate</small></td><td>{percent(est.log_drift, 2)}</td></tr>
          <tr><td>Drift standard error<small className={`frontier-risk ${Math.abs(est.drift_t) < 2 ? 'negative' : ''}`}>t = {fixed(est.drift_t)}{Math.abs(est.drift_t) < 2 ? ' · not significant' : ''}</small></td><td>{percent(est.drift_se, 1)}</td></tr>
          <tr><td>Volatility σ (annual)<small className="frontier-risk">historical {percent(est.historical_sigma, 1)} · EWMA {percent(est.ewma_sigma, 1)}</small></td><td>{percent(est.sigma, 2)}</td></tr>
          <tr><td>Skew · excess kurtosis<small className="frontier-risk">0 · 0 for a normal distribution</small></td><td>{fixed(est.skew)} · {fixed(est.excess_kurtosis, 1)}</td></tr>
          {params.map(([key, value]) => <tr key={key}><td>{PARAM_LABELS[key] ?? key}<small className="frontier-risk">{result.label}</small></td><td>{typeof value === 'number' ? (PERCENT_PARAMS.has(key) ? percent(value, 2) : fixed(value, key === 'omega' ? 8 : 3)) : String(value)}</td></tr>)}
        </tbody></table></div>
      </Panel>
      <Panel title="Price targets" subtitle={`Probability of finishing at or beyond each level in ${result.horizon} days`}>
        <div className="table-scroll"><table className="frontier-table"><thead><tr><th>Move</th><th>Price</th><th>Probability</th></tr></thead>
          <tbody>{term.targets.map((row: Result) => <tr key={row.move}><td className={tone(row.move)}>{row.move === 0 ? 'Above today' : `${row.move > 0 ? '≥ +' : '≤ '}${percent(row.move, 0)}`}</td><td>{money(row.price)}</td><td>{percent(row.probability, 1)}</td></tr>)}</tbody></table></div>
      </Panel>
    </div>
    <div className="research-grid">
      <Panel title="Return distribution" subtitle={`At ${result.horizon} days`}><ColumnChart title="Simulated return distribution" categories={histogramLabels(term.histogram.edges)} series={[{ label: 'Paths', values: term.histogram.counts, tone: 'series1' }]} /></Panel>
      {result.analytic ? <Panel title="GBM closed form vs simulation" subtitle={`Lognormal quantiles · simulated median off by ${percent(result.analytic.median_error, 2)}`}>
        <div className="table-scroll"><table className="frontier-table"><thead><tr><th>Percentile</th><th>Simulated</th><th>Closed form</th></tr></thead>
          <tbody>{['5', '25', '50', '75', '95'].map(p => <tr key={p}><td>{p}%</td><td>{money(term.price_percentiles[p])}</td><td>{money(result.analytic.percentiles[p])}</td></tr>)}
            <tr><td>Mean</td><td>{money(term.expected_price)}</td><td>{money(result.analytic.mean)}</td></tr><tr><td>P(gain)</td><td>{percent(term.p_up, 1)}</td><td>{percent(result.analytic.p_up, 1)}</td></tr></tbody></table></div>
      </Panel> : <Panel title="Why this model" subtitle={result.label}><p className="fineprint frontier-footnote">{{ student_t: 'Student-t shocks keep the same volatility as GBM but put more weight on extreme days; fewer degrees of freedom means fatter tails.', jump_diffusion: 'Merton jump diffusion adds sudden moves on top of a calmer diffusion: the jump rate, size and spread come from the days beyond four robust standard deviations.', garch: 'GARCH(1,1) starts from today\'s conditional volatility and lets it cluster and decay toward its long-run level at the fitted persistence.', bootstrap: 'The block bootstrap replays blocks of real (demeaned) returns, keeping their empirical shape and short-term dependence, rescaled to the chosen volatility.' }[result.model as string] ?? ''}</p></Panel>}
    </div>
    {result.comparison?.length > 1 && <Panel title="Model comparison" subtitle="Same history, drift and horizon; calibration columns show how often each model's bands held the realized price at past origins">
      <div className="table-scroll"><table className="frontier-table"><thead><tr><th>Model</th><th>Median</th><th>P(gain)</th><th>5%</th><th>95%</th><th>80% band held</th><th>95% band held</th></tr></thead>
        <tbody>{result.comparison.map((row: Result) => <tr key={row.model} className={row.model === result.model ? 'selected' : ''}><td>{row.label}{row.model === result.model ? ' ·  shown' : ''}</td>
          <td className={tone(row.median)}>{percent(row.median, 1)}</td><td>{percent(row.p_up, 1)}</td><td>{percent(row.percentiles['5'], 1)}</td><td>{percent(row.percentiles['95'], 1)}</td>
          <td className={row.coverage80 !== null && row.coverage80 < 0.65 ? 'negative' : ''}>{percent(row.coverage80, 0)}</td><td className={row.coverage95 !== null && row.coverage95 < 0.85 ? 'negative' : ''}>{percent(row.coverage95, 0)}</td></tr>)}</tbody></table></div>
    </Panel>}
    {cal && <Panel title="Calibration at past origins" subtitle={`${cal.origins} origins · 80% band held ${percent(cal.coverage80, 0)} · 95% held ${percent(cal.coverage95, 0)} · mean PIT ${fixed(cal.pit_mean)} (0.50 is unbiased)`}>
      <div className="table-scroll"><table className="frontier-table"><thead><tr><th>Origin</th><th>Start</th><th>Simulated median</th><th>Actual</th><th>Percentile of actual</th><th>In 80%</th><th>In 95%</th></tr></thead>
        <tbody>{cal.rows.map((row: Result) => <tr key={row.origin}><td>{row.origin}</td><td>{fixed(row.start)}</td><td>{fixed(row.median)}</td><td>{fixed(row.actual)}</td><td>{percent(row.pit, 0)}</td><td>{row.in80 ? '✓' : '·'}</td><td>{row.in95 ? '✓' : '·'}</td></tr>)}</tbody></table></div>
    </Panel>}
  </>;
}

function ReplayView({ result }: { result: Result }) {
  const available = result.episodes.filter((episode: Result) => episode.available);
  return <>
    <Panel title={`${result.subject} through historical crises`}>
      <div className="table-scroll"><table><thead><tr><th>Episode</th><th>Window</th><th>Strategy</th><th>Buy & hold</th><th>Strategy max DD</th><th>B&H max DD</th></tr></thead>
        <tbody>{result.episodes.map((episode: Result) => <tr key={episode.episode}><td>{episode.label}</td><td className="text">{episode.start} → {episode.end}</td>
          {episode.available ? <><td className={tone(episode.strategy_return)}>{percent(episode.strategy_return)}</td><td className={tone(episode.benchmark_return)}>{percent(episode.benchmark_return)}</td><td>{percent(episode.strategy_drawdown)}</td><td>{percent(episode.benchmark_drawdown)}</td></>
            : <td colSpan={4} className="text muted">{episode.reason}</td>}</tr>)}</tbody></table></div>
    </Panel>
    <div className="research-grid">{available.map((episode: Result) => <Panel key={episode.episode} title={episode.label}>
      <HighchartsChart title={`${episode.label} replay`} labels={episode.curve.timestamps} series={[{ label: 'Strategy', values: episode.curve.strategy, color: 'series1' }, { label: 'Buy & hold', values: episode.curve.benchmark, color: 'series2', dashed: true }]} />
    </Panel>)}</div>
  </>;
}

function ShockView({ result }: { result: Result }) {
  return <>
    <div className="metrics-grid">
      <KpiTile label="Shock P&L" value={money(result.total_pnl)} tone={tone(result.total_pnl)} detail={`${percent(result.equity_change)} of equity`} />
      <KpiTile label="Equity before → after" value={money(result.equity_after)} detail={`from ${money(result.equity)}`} />
    </div>
    <Panel title="Position impact"><div className="table-scroll"><table><thead><tr><th>Position</th><th>Book</th><th>Value</th><th>Shock</th><th>P&L</th><th>Basis</th></tr></thead>
      <tbody>{result.rows.map((row: Result, index: number) => <tr key={index}><td>{row.symbol}</td><td className="text">{row.book}</td><td>{money(row.market_value)}</td><td>{percent(row.shock)}</td><td className={tone(row.pnl)}>{row.pnl === null ? '—' : money(row.pnl)}</td><td className="text muted">{row.basis}</td></tr>)}</tbody></table>
      {!result.rows.length && <p className="empty-small">No held positions in paper books.</p>}</div></Panel>
  </>;
}

export function ForecastLab() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [tool, setTool] = useState<Tool>('projection');
  const [sources, setSources] = useState<{ report: Option[]; paper: Option[]; model: Option[] }>({ report: [], paper: [], model: [] });
  const [sourceKind, setSourceKind] = useState<'report' | 'paper' | 'model'>('report');
  const [sourceId, setSourceId] = useState('');
  const [method, setMethod] = useState('block_bootstrap');
  const [horizon, setHorizon] = useState(252);
  const [paths, setPaths] = useState(5000);
  const [block, setBlock] = useState(10);
  const [ddThreshold, setDdThreshold] = useState(20);
  const [symbol, setSymbol] = useState('SPY');
  const [datasets, setDatasets] = useState<{ id: string; symbol: string; row_count: number }[]>([]);
  const [datasetId, setDatasetId] = useState('');
  const [model, setModel] = useState('arima');
  const [modelParams, setModelParams] = useState<Record<string, number>>({});
  const [forecastHorizon, setForecastHorizon] = useState(20);
  const [simDrift, setSimDrift] = useState('historical');
  const [simVol, setSimVol] = useState('historical');
  const [simHorizon, setSimHorizon] = useState(126);
  const [simPaths, setSimPaths] = useState(5000);
  const [lookback, setLookback] = useState(756);
  const [riskFree, setRiskFree] = useState(4);
  const [simBlock, setSimBlock] = useState(10);
  const [simOrigins, setSimOrigins] = useState(10);
  const [compare, setCompare] = useState(true);
  const [origins, setOrigins] = useState(12);
  const [start, setStart] = useState('2018-01-01');
  const [episodes, setEpisodes] = useState<string[]>(['gfc', 'covid', 'rates_2022']);
  const [strategies, setStrategies] = useState<Option[]>([]);
  const [strategyId, setStrategyId] = useState('');
  const [shockMode, setShockMode] = useState<'asset_class' | 'beta'>('asset_class');
  const [shocks, setShocks] = useState<Record<string, number>>({ stock: -20, etf: -15, crypto: -40, option: -50 });
  const [benchmarkShock, setBenchmarkShock] = useState(-20);
  const [job, setJob] = useState<Job | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [history, setHistory] = useState<Listing[]>([]);
  const [error, setError] = useState('');
  const abort = useRef<AbortController | null>(null);
  const busy = job?.status === 'queued' || job?.status === 'running';

  async function refreshHistory() { setHistory((await api<{ forecasts: Listing[] }>('v1/forecasts')).forecasts); }
  useEffect(() => {
    Promise.all([
      api<Catalog>('v1/forecasts/catalog'), api<{ reports: { id: string; symbol: string; strategy: string; created_at: string }[] }>('v1/reports'),
      api<{ reports: { id: string; strategy: string; created_at: string }[] }>('v1/paper-runs'), api<{ models: { id: string; name: string; symbol: string }[] }>('v1/ml/models'),
      api<{ datasets: { id: string; symbol: string; row_count: number }[] }>('v1/datasets'), api<{ saved: { id: string; name: string; mode: string }[] }>('v1/strategies'),
    ]).then(([value, reports, paper, models, saved, strategyList]) => {
      setCatalog(value);
      const options = { report: reports.reports.map(r => ({ id: r.id, label: `${r.symbol} · ${r.strategy} · ${new Date(r.created_at).toLocaleDateString()}` })),
        paper: paper.reports.map(r => ({ id: r.id, label: `${r.strategy} · ${new Date(r.created_at).toLocaleDateString()}` })), model: models.models.map(m => ({ id: m.id, label: `${m.name} · ${m.symbol}` })) };
      setSources(options); setSourceId(options.report[0]?.id ?? '');
      setDatasets(saved.datasets);
      setStrategies(strategyList.saved.filter(s => s.mode === 'single').map(s => ({ id: s.id, label: s.name })));
    }).catch(e => setError(errorMessage(e, 'Forecast service unavailable.')));
    void refreshHistory().catch(() => {});
    return () => abort.current?.abort();
  }, []);

  const modelSpec = catalog?.models.find(item => item.key === model);
  const simModel = model.startsWith(MC) ? model.slice(MC.length) : null;

  function payload() {
    if (tool === 'projection') return { type: tool, source: { kind: sourceKind, id: sourceId }, settings: { method, horizon, paths, block, drawdown_threshold: ddThreshold / 100 } };
    if (tool === 'forecast' && simModel) return { type: 'simulation', instrument: { symbol, ...(datasetId ? { dataset_id: datasetId } : {}) }, start, end: new Date().toISOString().slice(0, 10),
      settings: { model: simModel, drift: simDrift, volatility: simVol, horizon: simHorizon, paths: simPaths, lookback, risk_free: riskFree / 100, block: simBlock, origins: simOrigins, compare } };
    if (tool === 'forecast') return { type: tool, instrument: { symbol, ...(datasetId ? { dataset_id: datasetId } : {}) }, start, end: new Date().toISOString().slice(0, 10),
      settings: { model, horizon: forecastHorizon, origins, params: Object.fromEntries((modelSpec?.params ?? []).map(p => [p.name, modelParams[p.name] ?? p.default])) } };
    if (tool === 'replay') return { type: tool, symbol, episodes, config: strategyId ? { strategy_id: strategyId } : { strategy: 'moving_average', fast: 20, slow: 50 } };
    return { type: tool, settings: shockMode === 'asset_class' ? { mode: shockMode, shocks: Object.fromEntries(Object.entries(shocks).map(([k, v]) => [k, v / 100])) } : { mode: shockMode, benchmark: 'SPY', benchmark_shock: benchmarkShock / 100 } };
  }

  async function run() {
    abort.current?.abort();
    const controller = new AbortController(); abort.current = controller;
    setError(''); setResult(null);
    if ((tool === 'forecast' || tool === 'replay') && !isSymbol(symbol)) { setError('Enter a valid symbol.'); return; }
    try {
      const submitted = await api<Job>('v1/forecasts', { method: 'POST', body: JSON.stringify(payload()), signal: controller.signal });
      setJob(submitted);
      for (let attempt = 0; attempt < 900; attempt++) {
        await pause(attempt < 10 ? 300 : 800, controller.signal);
        const current = await api<Job & { result?: Result }>(`v1/research/jobs/${submitted.id}`, { signal: controller.signal });
        setJob(current);
        if (current.status === 'succeeded') { setResult(current.result ?? null); await refreshHistory(); return; }
        if (current.status === 'failed') throw new Error(current.error || 'Forecast failed.');
        if (current.status === 'cancelled') throw new Error('The job was cancelled.');
      }
    } catch (e) { if (!controller.signal.aborted) setError(errorMessage(e, 'Forecast failed.')); }
  }

  async function open(item: Listing) {
    try {
      const value = await api<Result>(`v1/forecasts/${item.id}`);
      setResult(value); setJob(null);
      if (item.type === 'simulation') { setTool('forecast'); setModel(`${MC}${value.model ?? 'gbm'}`); } else setTool(item.type);
    }
    catch (e) { setError(errorMessage(e)); }
  }

  if (!catalog) return error ? <ErrorBanner>{error}</ErrorBanner> : <p className="fineprint">Loading forecast tools…</p>;
  const options = sources[sourceKind];
  return <div className="research-layout lab">
    <aside>
      <Panel title="Settings">
        <fieldset className="form-body" disabled={busy}>
          {tool === 'projection' && <>
            <label>Project<select aria-label="Projection source type" value={sourceKind} onChange={e => { const kind = e.target.value as typeof sourceKind; setSourceKind(kind); setSourceId(sources[kind][0]?.id ?? ''); }}>
              <option value="report">Backtest report</option><option value="paper">Paper backtest</option><option value="model">ML model (out-of-sample)</option></select></label>
            <label>Run<select aria-label="Projection source" value={sourceId} onChange={e => setSourceId(e.target.value)}>{options.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}</select></label>
            {!options.length && <p className="fineprint">Nothing saved yet — run a backtest, paper backtest or train a model first.</p>}
            <label>Method<select aria-label="Projection method" value={method} onChange={e => setMethod(e.target.value)}>{catalog.projection_methods.map(m => <option key={m} value={m}>{METHOD_LABELS[m] ?? m}</option>)}</select></label>
            <div className="field-pair"><label>Horizon <span>days</span><input type="number" min={5} max={2520} value={horizon} onChange={e => setHorizon(Number(e.target.value))} /></label><label>Paths<input type="number" min={100} max={20000} step={100} value={paths} onChange={e => setPaths(Number(e.target.value))} /></label></div>
            <div className="field-pair">{method === 'block_bootstrap' && <label>Mean block <span>days</span><input type="number" min={1} max={120} value={block} onChange={e => setBlock(Number(e.target.value))} /></label>}<label>Drawdown alert <span>%</span><input type="number" min={1} max={99} value={ddThreshold} onChange={e => setDdThreshold(Number(e.target.value))} /></label></div>
          </>}
          {(tool === 'forecast' || tool === 'replay') && <label>Symbol<input aria-label="Forecast symbol" value={symbol} onChange={e => { setSymbol(e.target.value.toUpperCase()); setDatasetId(''); }} /></label>}
          {tool === 'forecast' && <>
            <label>Data<select aria-label="Forecast data" value={datasetId} onChange={e => setDatasetId(e.target.value)}><option value="">Fetch daily history</option>{datasets.filter(d => d.symbol === symbol).map(d => <option key={d.id} value={d.id}>Saved · {d.row_count} rows · {d.id.slice(0, 6)}</option>)}</select></label>
            {!datasetId && <label>History from<input type="date" value={start} onChange={e => setStart(e.target.value)} /></label>}
            <label>Model<select aria-label="Forecast model" value={model} onChange={e => { setModel(e.target.value); setModelParams({}); }}>
              <optgroup label="Statistical forecast">{catalog.models.map(m => <option key={m.key} value={m.key}>{m.label}</option>)}</optgroup>
              {catalog.simulation && <optgroup label="Monte Carlo simulation">{catalog.simulation.models.map(m => <option key={m.key} value={`${MC}${m.key}`}>Monte Carlo · {m.label}</option>)}</optgroup>}
            </select></label>
            {simModel && catalog.simulation ? <>
              <div className="field-pair"><label>Drift<select aria-label="Drift estimate" value={simDrift} onChange={e => setSimDrift(e.target.value)}>{catalog.simulation.drifts.map(m => <option key={m.key} value={m.key}>{m.label}</option>)}</select></label>
                <label>Volatility<select aria-label="Volatility estimate" value={simVol} onChange={e => setSimVol(e.target.value)}>{catalog.simulation.volatilities.map(m => <option key={m.key} value={m.key}>{m.label}</option>)}</select></label></div>
              <div className="field-pair"><label>Lookback <span>days</span><input aria-label="Lookback" type="number" min={60} max={5040} step={21} value={lookback} onChange={e => setLookback(Number(e.target.value))} /></label>
                {simDrift === 'risk_neutral' ? <label>Risk-free <span>%</span><input aria-label="Simulation risk-free rate" type="number" min={0} max={20} step={0.25} value={riskFree} onChange={e => setRiskFree(Number(e.target.value))} /></label>
                  : simModel === 'bootstrap' ? <label>Mean block <span>days</span><input type="number" min={1} max={60} value={simBlock} onChange={e => setSimBlock(Number(e.target.value))} /></label> : <span />}</div>
              <div className="field-pair"><label>Horizon <span>days</span><input aria-label="Simulation horizon" type="number" min={1} max={756} value={simHorizon} onChange={e => setSimHorizon(Number(e.target.value))} /></label>
                <label>Paths<input aria-label="Simulation paths" type="number" min={100} max={20000} step={500} value={simPaths} onChange={e => setSimPaths(Number(e.target.value))} /></label></div>
              <div className="field-pair"><label>Calibration origins<input aria-label="Calibration origins" type="number" min={0} max={30} value={simOrigins} onChange={e => setSimOrigins(Number(e.target.value))} /></label>
                <label className="check"><input type="checkbox" checked={compare} onChange={e => setCompare(e.target.checked)} />Compare all models</label></div>
            </> : <>
              {modelSpec && modelSpec.params.length > 0 && <div className="field-pair">{modelSpec.params.map(p => <label key={p.name}>{p.name}<input type="number" min={p.min} max={p.max} value={modelParams[p.name] ?? p.default} onChange={e => setModelParams({ ...modelParams, [p.name]: Number(e.target.value) })} /></label>)}</div>}
              <div className="field-pair"><label>Horizon <span>bars</span><input aria-label="Forecast horizon" type="number" min={1} max={252} value={forecastHorizon} onChange={e => setForecastHorizon(Number(e.target.value))} /></label><label>Backtest origins<input type="number" min={0} max={40} value={origins} onChange={e => setOrigins(Number(e.target.value))} /></label></div>
            </>}
          </>}
          {tool === 'replay' && <>
            <label>Strategy<select aria-label="Replay strategy" value={strategyId} onChange={e => setStrategyId(e.target.value)}><option value="">Moving-average trend 20/50</option>{strategies.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}</select></label>
            <fieldset className="check-list"><legend>Episodes</legend>{catalog.episodes.map(ep => <label key={ep.key} className="check" title={`${ep.start} → ${ep.end}`}><input type="checkbox" checked={episodes.includes(ep.key)} onChange={e => setEpisodes(e.target.checked ? [...episodes, ep.key] : episodes.filter(k => k !== ep.key))} />{ep.label}</label>)}</fieldset>
          </>}
          {tool === 'shock' && <>
            <label>Shock type<select aria-label="Shock type" value={shockMode} onChange={e => setShockMode(e.target.value as typeof shockMode)}><option value="asset_class">By asset class</option><option value="beta">S&P 500 move × beta</option></select></label>
            {shockMode === 'asset_class' ? <div className="field-pair">{catalog.asset_classes.map(kind => <label key={kind}>{kind} <span>%</span><input aria-label={`${kind} shock`} type="number" min={-100} max={500} value={shocks[kind] ?? 0} onChange={e => setShocks({ ...shocks, [kind]: Number(e.target.value) })} /></label>)}</div>
              : <label>SPY move <span>%</span><input type="number" min={-100} max={100} value={benchmarkShock} onChange={e => setBenchmarkShock(Number(e.target.value))} /></label>}
          </>}
          <button type="button" className="primary" disabled={busy || (tool === 'projection' && !sourceId) || (tool === 'replay' && !episodes.length)} onClick={() => void run()}>{busy ? 'Running…' : 'Run'}<span aria-hidden="true">↗</span></button>
          {job && <JobProgress job={job} />}
        </fieldset>
      </Panel>
      <Panel title="Saved runs">
        <ul className="run-list">{history.map(item => <li key={item.id}><button onClick={() => void open(item)}><div><strong>{item.subject}</strong><span>{item.type} · {new Date(item.created_at).toLocaleString()}</span></div></button></li>)}</ul>
        {!history.length && <p className="empty-small">Completed projections and forecasts are saved here.</p>}
      </Panel>
    </aside>
    <div className="results-column">
      <ButtonTabs label="Forecast tool" items={TOOLS} active={tool} onSelect={value => { setTool(value); setResult(null); setJob(null); }} disabled={busy} />
      {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
      {result?.type === 'projection' && <ProjectionView result={result} />}
      {result?.type === 'forecast' && <ForecastView result={result} />}
      {result?.type === 'simulation' && <SimulationView result={result} />}
      {result?.type === 'replay' && <ReplayView result={result} />}
      {result?.type === 'shock' && <ShockView result={result} />}
      {result && <details className="panel assumptions"><summary>Assumptions</summary><ul>{(result.assumptions ?? []).map((item: string) => <li key={item}>{item}</li>)}</ul></details>}
      {!result && !busy && <EmptyState title={{ projection: 'Where could this strategy go?', forecast: simModel ? 'Simulate thousands of price paths.' : 'Forecast a price with honest error bars.', replay: 'How would it have survived a crisis?', shock: 'Stress the paper portfolio.' }[tool]}>
        {{ projection: 'Resample realized returns into thousands of future paths: fan charts, loss probability, VaR/CVaR and drawdown odds.',
          forecast: simModel ? 'Estimate drift and volatility from historical returns, then simulate with geometric Brownian motion — or fat tails, jumps, GARCH or a bootstrap — and check the bands against past outcomes.'
            : 'ARIMA, exponential smoothing or quantile boosting with 80/95% intervals, scored against a random walk at past origins. Pick a Monte Carlo model to simulate price paths instead.',
          replay: 'Replay the dot-com bust, 2008, COVID or the 2022 rate shock through a saved strategy and compare with buy & hold.',
          shock: 'Apply asset-class moves or a market shock scaled by each position’s beta to see instant P&L.' }[tool]}
      </EmptyState>}
    </div>
  </div>;
}
