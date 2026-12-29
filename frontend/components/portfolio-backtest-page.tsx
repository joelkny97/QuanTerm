"use client";

import Link from 'next/link';
import { FormEvent, useEffect, useRef, useState } from 'react';
import { api, pause } from '../lib/api';
import { dateUTC, errorMessage, money, percent, tone } from '../lib/format';
import { frontierLink } from '../lib/research';
import { parseUniverse, type PortfolioCatalog, type PortfolioReport } from '../lib/portfolio-backtest';
import type { Job } from '../lib/types';
import { ExposureTiles } from './exposure-tiles';
import { HighchartsChart } from './highcharts-chart';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';

const yearsAgo = (years: number) => { const day = new Date(); day.setFullYear(day.getFullYear() - years); return day.toISOString().slice(0, 10); };

export function PortfolioBacktestPage() {
  const [catalog, setCatalog] = useState<PortfolioCatalog | null>(null);
  const [universe, setUniverse] = useState('AAPL MSFT NVDA AMZN GOOGL META JPM XOM JNJ KO');
  const [strategy, setStrategy] = useState('momentum');
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [rebalance, setRebalance] = useState('monthly');
  const [start, setStart] = useState(yearsAgo(10));
  const [end, setEnd] = useState(new Date().toISOString().slice(0, 10));
  const [benchmark, setBenchmark] = useState('SPY');
  const [costs, setCosts] = useState({ commission_bps: 5, slippage_bps: 5, max_weight: 1, allow_short: false, borrow_bps: 0 });
  const [report, setReport] = useState<PortfolioReport | null>(null);
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [armed, setArmed] = useState('');
  const [lastRequest, setLastRequest] = useState<Record<string, unknown> | null>(null);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    api<PortfolioCatalog>('v1/research/portfolio/catalog').then(value => { setCatalog(value); setParams({ ...(value.builtins.find(item => item.kind === 'momentum')?.params ?? {}) }); })
      .catch(failure => setError(errorMessage(failure, 'Unable to load portfolio strategies.')));
    return () => abort.current?.abort();
  }, []);

  const module = catalog?.modules.find(item => `custom:${item.key}` === strategy);
  const builtin = catalog?.builtins.find(item => item.kind === strategy);
  function choose(value: string) {
    setStrategy(value);
    const chosenModule = catalog?.modules.find(item => `custom:${item.key}` === value);
    setParams(chosenModule ? Object.fromEntries(chosenModule.params.map(param => [param.name, param.default])) : { ...(catalog?.builtins.find(item => item.kind === value)?.params ?? {}) });
  }

  async function run(event: FormEvent) {
    event.preventDefault();
    const symbols = parseUniverse(universe);
    if (symbols.length < 2) { setError('Enter at least two symbols.'); return; }
    abort.current?.abort(); const controller = new AbortController(); abort.current = controller;
    setBusy(true); setError(''); setStatus('Submitting portfolio backtest…');
    try {
      const definition = module ? { kind: 'custom', key: module.key, params } : { kind: strategy, params };
      const portfolio = { universe: symbols, strategy: definition, rebalance, ...(benchmark ? { benchmark } : {}), ...costs };
      setLastRequest(portfolio); setArmed('');
      const job = await api<Job>('v1/research/portfolio', { method: 'POST', signal: controller.signal, body: JSON.stringify({ ...portfolio, start, end }) });
      for (let attempt = 0; attempt < 600; attempt++) {
        const state = await api<Job & { result?: PortfolioReport }>(`v1/research/jobs/${job.id}`, { signal: controller.signal });
        if (state.status === 'succeeded' && state.result) { setReport(state.result); setStatus('Run complete'); return; }
        if (state.status === 'failed' || state.status === 'cancelled') throw new Error(state.error || 'The portfolio backtest failed.');
        setStatus(state.stage ? `Running · ${state.stage}…` : 'Queued…');
        await pause(750, controller.signal);
      }
      throw new Error('The run is taking long; check Recent jobs later.');
    } catch (failure) { if (!controller.signal.aborted) { setError(errorMessage(failure, 'Unable to run the portfolio backtest.')); setStatus(''); } }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }

  async function armLive() {
    if (!lastRequest || !report) return;
    try {
      const result = await api<{ name: string; latest: { action: string } | null }>('v1/signals/armed', { method: 'POST', body: JSON.stringify({ name: `${report.manifest.strategy_label} · ${(lastRequest.universe as string[]).length} names`, portfolio: lastRequest }) });
      setArmed(`${result.name} armed · latest: ${result.latest?.action ?? 'no decision yet'}`);
    } catch (failure) { setError(errorMessage(failure, 'Unable to arm this portfolio.')); }
  }

  const paramSpecs = module ? module.params.map(param => ({ name: param.name, kind: param.kind })) : Object.entries(builtin?.params ?? {}).map(([name, value]) => ({ name, kind: typeof value === 'boolean' ? 'bool' : 'int' }));
  const latest = report ? Object.entries(report.latest_weights).sort((a, b) => b[1] - a[1]) : [];
  return <div className="research-layout">
    <aside>
      <Panel className="config-panel" title="Portfolio backtest" subtitle="Cross-sectional weights across a universe, rebalanced on a schedule">
        <form className="form-body" onSubmit={run}>
          <label>Universe <span>2–{catalog?.max_universe ?? 30} symbols, one market</span><textarea aria-label="Universe" rows={3} value={universe} onChange={e => setUniverse(e.target.value)} /></label>
          <label>Strategy<select aria-label="Portfolio strategy" value={strategy} onChange={e => choose(e.target.value)}>
            <optgroup label="Built-in">{catalog?.builtins.map(item => <option key={item.kind} value={item.kind}>{item.label}</option>)}</optgroup>
            {catalog && catalog.modules.length > 0 && <optgroup label="SDK portfolio modules">{catalog.modules.map(item => <option key={item.key} value={`custom:${item.key}`}>{item.name}</option>)}</optgroup>}
          </select></label>
          {module && <p className="fineprint">{module.description}</p>}
          <div className="field-pair wrap">{paramSpecs.map(param => <label key={param.name}>{param.name.replace(/_/g, ' ')}{param.kind === 'bool'
            ? <select aria-label={`Parameter ${param.name}`} value={String(params[param.name])} onChange={e => setParams({ ...params, [param.name]: e.target.value === 'true' })}><option value="false">false</option><option value="true">true</option></select>
            : <input aria-label={`Parameter ${param.name}`} type="number" step={param.kind === 'int' ? 1 : 'any'} value={String(params[param.name] ?? '')} onChange={e => setParams({ ...params, [param.name]: Number(e.target.value) })} />}</label>)}</div>
          <div className="field-pair"><label>Rebalance<select aria-label="Rebalance" value={rebalance} onChange={e => setRebalance(e.target.value)}>{(catalog?.rebalance ?? ['monthly']).map(value => <option key={value}>{value}</option>)}</select></label>
            <label>Benchmark <span>optional</span><input aria-label="Benchmark" value={benchmark} maxLength={20} onChange={e => setBenchmark(e.target.value.toUpperCase())} /></label></div>
          <div className="field-pair"><label>From<input type="date" required value={start} onChange={e => setStart(e.target.value)} /></label><label>To<input type="date" required value={end} min={start} onChange={e => setEnd(e.target.value)} /></label></div>
          <div className="field-pair"><label>Commission <span>bps</span><input type="number" min="0" step="0.1" value={costs.commission_bps} onChange={e => setCosts({ ...costs, commission_bps: Number(e.target.value) })} /></label>
            <label>Slippage <span>bps</span><input type="number" min="0" step="0.1" value={costs.slippage_bps} onChange={e => setCosts({ ...costs, slippage_bps: Number(e.target.value) })} /></label></div>
          <label>Max weight per name <span>%</span><input type="number" min="1" max="100" value={Math.round(costs.max_weight * 100)} onChange={e => setCosts({ ...costs, max_weight: Number(e.target.value) / 100 })} /></label>
          <label className="check"><input type="checkbox" checked={costs.allow_short} onChange={e => setCosts({ ...costs, allow_short: e.target.checked })} /> Allow short selling</label>
          {costs.allow_short && <label>Borrow cost <span>bps / year</span><input type="number" min="0" value={costs.borrow_bps} onChange={e => setCosts({ ...costs, borrow_bps: Number(e.target.value) })} /></label>}
          <p className="fineprint">Decisions at each rebalance close fill at the next open. A universe picked with hindsight (today&apos;s winners) overstates every result.</p>
          <button className="primary" type="submit" disabled={busy || !catalog}>{busy ? 'Running…' : 'Run portfolio backtest'}<span aria-hidden="true">↗</span></button>
        </form>
      </Panel>
    </aside>
    <div className="results-column">
      {error && <ErrorBanner title="Portfolio backtest failed" onDismiss={() => setError('')}>{error}</ErrorBanner>}
      <div className={`run-progress ${busy ? 'is-running' : ''}`} role="status" aria-live="polite">{busy && <span className="spinner" />}{status || (report ? `${report.manifest.sessions} sessions · ${report.manifest.strategy_label}` : 'Choose a universe and a strategy.')}</div>
      {report && lastRequest && <div className="export-controls"><button className="secondary" onClick={() => void armLive()}>Arm live</button><Link className="text-link" href={frontierLink(lastRequest.universe as string[], start, end, report.latest_weights)} title="Random portfolios, the efficient frontier and the maximum-Sharpe mix of this universe, with these weights marked">Optimize on frontier →</Link>{armed && <p className="fineprint" role="note">{armed}. <Link href="/signals">View live signals →</Link></p>}</div>}
      {report ? <>
        <div className="metrics-grid">
          <KpiTile label="Total return" value={percent(report.metrics.total_return)} detail={`${report.manifest.benchmark} ${percent(report.benchmark_metrics.total_return)}`} tone={tone(report.metrics.total_return) || 'positive'} />
          <KpiTile label="Sharpe ratio" value={report.metrics.sharpe?.toFixed(2) ?? '—'} detail={`Benchmark ${report.benchmark_metrics.sharpe?.toFixed(2) ?? '—'}`} />
          <KpiTile label="Max drawdown" value={percent(report.metrics.max_drawdown)} detail={`Benchmark ${percent(report.benchmark_metrics.max_drawdown)}`} />
          <KpiTile label="Turnover" value={`${(report.metrics.turnover ?? 0).toFixed(1)}×`} detail={`${report.metrics.rebalances ?? 0} rebalances · ${money(report.metrics.fees_paid ?? 0)} fees`} />
        </div>
        <ExposureTiles exposure={report.exposure} />
        <Panel title="Equity" subtitle={`Strategy vs ${report.manifest.benchmark}`}>
          <HighchartsChart title="Portfolio equity" labels={report.curves.timestamps.map(stamp => stamp.slice(0, 10))}
            series={[{ label: report.manifest.strategy_label, values: report.curves.equity, color: 'series1' }, { label: report.manifest.benchmark, values: report.curves.benchmark_equity, color: 'series2', dashed: true }]} />
        </Panel>
        <div className="two-column">
          <Panel title="Latest target weights" subtitle="Decided at the last rebalance close">
            <div className="table-scroll"><table><thead><tr><th>Symbol</th><th>Weight</th></tr></thead><tbody>{latest.map(([symbol, weight]) => <tr key={symbol}><td>{symbol}</td><td className={tone(weight)}>{percent(weight, 1)}</td></tr>)}</tbody></table>{!latest.length && <p className="empty-small">No positions.</p>}</div>
          </Panel>
          <Panel title="P&amp;L by name" subtitle="Price moves, fills and fees; sums with borrow cost to the equity change">
            <div className="table-scroll"><table><thead><tr><th>Symbol</th><th>P&amp;L</th></tr></thead><tbody>{report.contributions.map(item => <tr key={item.symbol}><td>{item.symbol}</td><td className={tone(item.pnl)}>{money(item.pnl)}</td></tr>)}</tbody></table></div>
          </Panel>
        </div>
        <Panel title="Holdings at each rebalance" subtitle="Actual weights at the decision close (latest first)">
          <div className="table-scroll"><table><thead><tr><th>Date</th><th>Holdings</th><th>Cash</th></tr></thead><tbody>{report.holdings.slice(-24).reverse().map(row => <tr key={row.timestamp}><td>{dateUTC(row.timestamp)}</td>
            <td className="text">{Object.entries(row.weights).sort((a, b) => b[1] - a[1]).map(([symbol, weight]) => `${symbol} ${percent(weight, 0)}`).join(' · ') || '—'}</td><td>{percent(row.cash, 0)}</td></tr>)}</tbody></table></div>
        </Panel>
        <Panel title="Fills" subtitle={`${report.fill_count} fills${report.fill_count > report.fills.length ? ` · latest ${report.fills.length} shown` : ''}`}>
          <div className="table-scroll"><table><thead><tr><th>Date</th><th>Symbol</th><th>Shares</th><th>Price</th><th>Fee</th></tr></thead><tbody>{report.fills.slice(-50).reverse().map((fill, index) => <tr key={index}><td>{dateUTC(fill.timestamp)}</td><td>{fill.symbol}</td><td className={tone(fill.quantity)}>{fill.quantity}</td><td>{money(fill.price)}</td><td>{money(fill.fee)}</td></tr>)}</tbody></table></div>
        </Panel>
        <details className="panel assumptions"><summary>Assumptions &amp; data</summary><ul>{report.manifest.assumptions.map(item => <li key={item}>{item}</li>)}{report.manifest.data.map(item => <li key={item.symbol}>{item.symbol}: {item.bars} sessions from {item.source}</li>)}</ul></details>
      </> : !error && <EmptyState title="Rank, weight and rebalance a universe.">Momentum, low volatility, inverse volatility or your own SDK portfolio module (with point-in-time fundamentals), filled at the next open with costs.</EmptyState>}
    </div>
  </div>;
}
