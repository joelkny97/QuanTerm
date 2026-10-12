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
interface Catalog { projection_methods: string[]; models: { key: string; label: string; params: { name: string; default: number; min: number; max: number }[] }[]; episodes: { key: string; label: string; start: string; end: string }[]; asset_classes: string[] }
interface Listing { id: string; type: Tool; subject: string; created_at: string; headline: Record<string, number | string | null> }
type Result = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any -- documents vary by tool
type Option = { id: string; label: string };

const TOOLS = [['projection', 'Strategy projection'], ['forecast', 'Price forecast'], ['replay', 'Crisis replay'], ['shock', 'Portfolio shock']] as const;
const METHOD_LABELS: Record<string, string> = { block_bootstrap: 'Block bootstrap (keeps volatility clusters)', bootstrap: 'i.i.d. bootstrap', student_t: 'Student-t fit' };
const fixed = (value: number | null | undefined, digits = 2) => value === null || value === undefined ? '—' : value.toFixed(digits);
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

  function payload() {
    if (tool === 'projection') return { type: tool, source: { kind: sourceKind, id: sourceId }, settings: { method, horizon, paths, block, drawdown_threshold: ddThreshold / 100 } };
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
    try { setResult(await api<Result>(`v1/forecasts/${item.id}`)); setTool(item.type); setJob(null); }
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
            <label>Model<select aria-label="Forecast model" value={model} onChange={e => { setModel(e.target.value); setModelParams({}); }}>{catalog.models.map(m => <option key={m.key} value={m.key}>{m.label}</option>)}</select></label>
            {modelSpec && modelSpec.params.length > 0 && <div className="field-pair">{modelSpec.params.map(p => <label key={p.name}>{p.name}<input type="number" min={p.min} max={p.max} value={modelParams[p.name] ?? p.default} onChange={e => setModelParams({ ...modelParams, [p.name]: Number(e.target.value) })} /></label>)}</div>}
            <div className="field-pair"><label>Horizon <span>bars</span><input aria-label="Forecast horizon" type="number" min={1} max={252} value={forecastHorizon} onChange={e => setForecastHorizon(Number(e.target.value))} /></label><label>Backtest origins<input type="number" min={0} max={40} value={origins} onChange={e => setOrigins(Number(e.target.value))} /></label></div>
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
      {result?.type === 'replay' && <ReplayView result={result} />}
      {result?.type === 'shock' && <ShockView result={result} />}
      {result && <details className="panel assumptions"><summary>Assumptions</summary><ul>{(result.assumptions ?? []).map((item: string) => <li key={item}>{item}</li>)}</ul></details>}
      {!result && !busy && <EmptyState title={{ projection: 'Where could this strategy go?', forecast: 'Forecast a price with honest error bars.', replay: 'How would it have survived a crisis?', shock: 'Stress the paper portfolio.' }[tool]}>
        {{ projection: 'Resample realized returns into thousands of future paths: fan charts, loss probability, VaR/CVaR and drawdown odds.',
          forecast: 'ARIMA, exponential smoothing or quantile boosting with 80/95% intervals, scored against a random walk at past origins.',
          replay: 'Replay the dot-com bust, 2008, COVID or the 2022 rate shock through a saved strategy and compare with buy & hold.',
          shock: 'Apply asset-class moves or a market shock scaled by each position’s beta to see instant P&L.' }[tool]}
      </EmptyState>}
    </div>
  </div>;
}
