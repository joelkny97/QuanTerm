"use client";

import { type ReactNode, useMemo, useState } from 'react';
import { percent, tone } from '../../lib/format';
import type { Correlation, EvaluateResult, StatsResult, SymbolResult } from '../../lib/research';
import { HighchartsChart } from '../highcharts-chart';
import { KpiTile } from '../ui/feedback';
import { Panel } from '../ui/panel';
import { ButtonTabs } from '../ui/tabs';
import { ColumnChart, SignalChart } from './charts';

const fixed = (value: number | null | undefined, digits = 2) => value === null || value === undefined ? '—' : value.toFixed(digits);
const pvalue = (value: number | null | undefined) => value === null || value === undefined ? '—' : value < 0.001 ? '<0.001' : value.toFixed(3);

export function Heatmap({ data, title }: { data: Correlation | { symbols: string[]; matrix: (number | null)[][]; observations: number }; title: string }) {
  return <div className="table-scroll heatmap"><table aria-label={title}>
    <thead><tr><th />{data.symbols.map(symbol => <th key={symbol}>{symbol}</th>)}</tr></thead>
    <tbody>{data.matrix.map((row, i) => <tr key={data.symbols[i]}><th scope="row">{data.symbols[i]}</th>{row.map((value, j) => {
      const strength = value === null ? 0 : Math.min(Math.abs(value), 1);
      return <td key={j} className={value !== null && value < 0 ? 'neg' : 'pos'} style={{ ['--strength' as string]: strength.toFixed(2) }}>{fixed(value)}</td>;
    })}</tr>)}</tbody>
  </table><p className="retention">{data.observations} daily return observations.</p></div>;
}

function SymbolDiagnostics({ result }: { result: SymbolResult }) {
  const d = result.diagnostics;
  const curves = useMemo(() => d ? [
    { label: 'Signal (next-bar, no costs)', values: d.curves.equity.map(v => v ?? null), color: 'series1' as const },
    { label: 'Buy & hold', values: d.curves.benchmark.map(v => v ?? null), color: 'series2' as const, dashed: true },
  ] : [], [d]);
  return <>
    <Panel title={`${result.symbol} · price and signals`} subtitle={`${result.timestamps[0]} → ${result.timestamps.at(-1)} · ${result.entries.length} entries · ${result.source.dataset_id ? 'dataset ' + result.source.dataset_id.slice(0, 8) : result.source.source ?? ''}`}>
      <SignalChart result={result} />
      {result.conditions.length > 0 && <p className="retention">{result.conditions.map(c => `${c.id}: true on ${c.true_bars} bars`).join(' · ')}</p>}
    </Panel>
    {d ? <>
      <div className="metrics-grid">
        <KpiTile label="Signals" value={String(d.signals)} detail={`Exposure ${percent(d.exposure, 0)} · turnover ${fixed(d.turnover, 3)}`} />
        <KpiTile label={`Hit rate (${d.horizons[1]?.horizon ?? 5}d)`} value={percent(d.horizons[1]?.hit_rate ?? null, 0)} detail={`Mean ${percent(d.horizons[1]?.mean_return ?? null)} vs ${percent(d.horizons[1]?.baseline_return ?? null)} baseline`} />
        <KpiTile label="IC / rank IC" value={`${fixed(d.ic, 3)} / ${fixed(d.rank_ic, 3)}`} detail="Score vs next-bar return" />
        <KpiTile label="Signal return" value={percent(d.total_return)} tone={tone(d.total_return)} detail={`Sharpe ${fixed(d.sharpe)} · max DD ${percent(d.max_drawdown)} · B&H ${percent(d.benchmark_return)}`} />
      </div>
      <div className="research-grid">
        <Panel title="Forward returns after entries">
          <div className="table-scroll"><table><thead><tr><th>Horizon</th><th>Signals</th><th>Hit rate</th><th>Mean</th><th>Baseline</th></tr></thead>
            <tbody>{d.horizons.map(h => <tr key={h.horizon}><td>{h.horizon} bars</td><td>{h.signals}</td><td>{percent(h.hit_rate, 1)}</td><td className={tone(h.mean_return)}>{percent(h.mean_return)}</td><td>{percent(h.baseline_return)}</td></tr>)}</tbody></table></div>
          <ColumnChart title={`${result.symbol} signal decay`} categories={d.decay.map((_, i) => `${i + 1}`)} series={[{ label: 'Mean forward return after entry', values: d.decay }]} percent />
        </Panel>
        <Panel title="Signal equity" subtitle="Research view: position from the next bar, close to close">
          <HighchartsChart title={`${result.symbol} signal equity`} labels={result.timestamps} series={curves} />
          {d.histogram && <ColumnChart title={`${result.symbol} next-bar return distribution`} categories={d.histogram.edges.slice(0, -1).map(edge => `${(edge * 100).toFixed(1)}%`)} series={[{ label: 'Entries', values: d.histogram.counts, tone: 'series1' }]} />}
        </Panel>
      </div>
    </> : <p className="fineprint">Choose an entry condition in the Signal section to see diagnostics.</p>}
  </>;
}

export function EvaluateResults({ result }: { result: EvaluateResult }) {
  const [symbol, setSymbol] = useState(result.results[0]?.symbol ?? '');
  const current = result.results.find(item => item.symbol === symbol) ?? result.results[0];
  return <div className="results-column">
    {result.results.length > 1 && <ButtonTabs label="Instrument" items={result.results.map(item => [item.symbol, item.symbol] as const)} active={current.symbol} onSelect={setSymbol} />}
    <SymbolDiagnostics key={current.symbol} result={current} />
    {result.correlation && <Panel title="Return correlation"><Heatmap data={result.correlation} title="Return correlation" /></Panel>}
    <details className="panel assumptions"><summary>Assumptions</summary><ul>{result.assumptions.map(item => <li key={item}>{item}</li>)}</ul></details>
  </div>;
}

type Row = Record<string, unknown>;

export function StatsResults({ result }: { result: StatsResult }) {
  const notes = (result.notes as string[] | undefined) ?? [];
  let body: ReactNode = null;
  if (result.test === 'stationarity') {
    const rows = result.rows as Row[];
    body = <div className="table-scroll"><table><thead><tr><th>Instrument</th><th>Verdict</th><th>ADF p</th><th>KPSS p</th><th>Hurst</th><th>Half-life</th><th>Obs</th></tr></thead>
      <tbody>{rows.map(r => <tr key={String(r.symbol)}><td>{String(r.symbol)}</td><td className="text"><span className={`status-pill ${r.verdict === 'stationary' ? 'ok' : r.verdict === 'non-stationary' ? 'bad' : ''}`}>{String(r.verdict)}</span></td>
        <td>{pvalue(r.adf_p as number)}</td><td>{pvalue(r.kpss_p as number)}</td><td>{fixed(r.hurst as number, 3)}</td><td>{fixed(r.half_life as number, 1)}</td><td>{String(r.observations)}</td></tr>)}</tbody></table></div>;
  } else if (result.test === 'cointegration') {
    const pairs = result.pairs as (Row & { spread: { timestamps: string[]; values: (number | null)[] } })[];
    const johansen = result.johansen as { trace: number[]; critical_95: number[]; rank: number } | undefined;
    body = <>
      <div className="table-scroll"><table><thead><tr><th>Y</th><th>X</th><th>EG p</th><th>Hedge ratio</th><th>Spread ADF p</th><th>Half-life</th><th>Spread z now</th></tr></thead>
        <tbody>{pairs.map(p => <tr key={`${p.y}-${p.x}`}><td>{String(p.y)}</td><td>{String(p.x)}</td><td className={(p.eg_p as number) < 0.05 ? 'positive' : ''}>{pvalue(p.eg_p as number)}</td><td>{fixed(p.hedge_ratio as number, 3)}</td><td>{pvalue(p.spread_adf_p as number)}</td><td>{fixed(p.half_life as number, 1)}</td><td>{fixed(p.spread_z as number)}</td></tr>)}</tbody></table></div>
      {pairs[0] && <HighchartsChart title={`${pairs[0].y} vs ${pairs[0].x} spread`} labels={pairs[0].spread.timestamps} series={[{ label: `${pairs[0].y} − β·${pairs[0].x}`, values: pairs[0].spread.values, color: 'series1' }]} />}
      {johansen && <p className="retention">Johansen trace: {johansen.trace.map((value, i) => `r≤${i}: ${value.toFixed(2)} (95% ${johansen.critical_95[i].toFixed(2)})`).join(' · ')} → cointegration rank {johansen.rank}</p>}
    </>;
  } else if (result.test === 'autocorrelation') {
    const rows = result.rows as (Row & { acf: number[]; pacf: number[]; band: number })[];
    body = rows.map(r => <div key={String(r.symbol)}><p className="retention">{String(r.symbol)} · Ljung–Box p {pvalue(r.ljung_box_p as number)} · ±{fixed(r.band, 3)} band</p>
      <ColumnChart title={`${r.symbol} autocorrelation`} categories={r.acf.map((_, i) => `${i + 1}`)} series={[{ label: 'ACF', values: r.acf, tone: 'series1' }, { label: 'PACF', values: r.pacf, tone: 'series3' }]} band={r.band} /></div>);
  } else if (result.test === 'regression') {
    const coefficients = result.coefficients as Row[];
    body = <>
      <div className="book-grid"><div><span>R²</span><strong>{fixed(result.r_squared as number, 3)}</strong></div><div><span>Alpha (annualized)</span><strong className={tone(result.alpha_annualized as number)}>{percent(result.alpha_annualized as number)}</strong></div>
        <div><span>Residual vol</span><strong>{percent(result.residual_vol_annualized as number)}</strong></div><div><span>Observations</span><strong>{String(result.observations)}</strong></div></div>
      <div className="table-scroll"><table><thead><tr><th>Term</th><th>Beta</th><th>t-stat</th><th>p-value</th></tr></thead>
        <tbody>{coefficients.map(c => <tr key={String(c.name)}><td>{c.name === 'const' ? 'Intercept (daily)' : String(c.name)}</td><td>{fixed(c.beta as number, 4)}</td><td>{fixed(c.t as number)}</td><td className={(c.p as number) < 0.05 ? 'positive' : ''}>{pvalue(c.p as number)}</td></tr>)}</tbody></table></div>
    </>;
  } else if (result.test === 'clusters') {
    body = <Heatmap data={result as unknown as Correlation} title="Clustered correlation" />;
  }
  return <Panel title={`Test · ${result.test}`} subtitle={`As of ${new Date(String(result.as_of)).toLocaleString()}`}>
    {body}
    {notes.length > 0 && <ul className="notes">{notes.map(note => <li key={note}>{note}</li>)}</ul>}
  </Panel>;
}
