"use client";

import { useMemo } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/modules/coloraxis.src.js';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { useChartColors } from '../../lib/chart-theme';
import type { FrontierPortfolioKey, FrontierResult } from '../../lib/research';

const pct = (value: number) => `${(value * 100).toFixed(1)}%`;
const MARKERS: { key: FrontierPortfolioKey; symbol: string; color: 'ink' | 'up' | 'series2' | 'series3' | 'muted' }[] = [
  { key: 'max_sharpe', symbol: 'diamond', color: 'up' },
  { key: 'min_variance', symbol: 'triangle', color: 'series2' },
  { key: 'equal_weight', symbol: 'square', color: 'muted' },
  { key: 'current', symbol: 'triangle-down', color: 'ink' },
];

/** Random portfolios coloured by Sharpe, the efficient frontier, the capital market line, single assets and the named portfolios. */
export function FrontierChart({ result }: { result: FrontierResult }) {
  const colors = useChartColors();
  const options = useMemo<ChartOptions>(() => {
    const axisLabels = { style: { color: colors.muted, fontSize: '10px' } };
    const { random, portfolios, capital_market_line: cml } = result;
    const vols = [...random.volatility, ...result.assets.map(a => a.volatility ?? 0), ...result.frontier.map(p => p.volatility ?? 0)];
    const maxVol = Math.max(...vols) * 1.05;
    const rets = [...random.expected_return, ...result.assets.map(a => a.expected_return ?? 0), ...result.frontier.map(p => p.expected_return ?? 0)];
    const maxRet = Math.max(...rets), minRet = Math.min(0, ...rets);
    const top = maxRet + (maxRet - minRet) * 0.1;
    // The capital market line stops where it leaves the data's return range, so it does not stretch the axis.
    const cmlEnd = cml.slope && cml.slope > 0 ? Math.min(maxVol, (top - cml.risk_free) / cml.slope) : 0;
    const [low, high] = random.sharpe_range;
    const tooltip = (name: string, vol: number, ret: number, sharpe?: number | null) =>
      `<b>${name}</b><br/>Volatility ${pct(vol)}<br/>Expected return ${pct(ret)}${sharpe === null || sharpe === undefined ? '' : `<br/>Sharpe ${sharpe.toFixed(2)}`}`;
    return {
      chart: { backgroundColor: 'transparent', animation: false, style: { fontFamily: colors.font }, spacing: [8, 8, 12, 8], zooming: { type: 'xy' } },
      title: { text: undefined },
      accessibility: { description: `Efficient frontier of ${result.universe.join(', ')} with ${random.plotted} of ${random.count} random portfolios coloured by Sharpe ratio` },
      credits: { enabled: false },
      legend: { itemStyle: { color: colors.muted, fontWeight: 'normal', fontSize: '11px' }, itemHoverStyle: { color: colors.ink } },
      colorAxis: { min: low ?? undefined, max: high ?? undefined, startOnTick: false, endOnTick: false, stops: [[0, colors.down], [0.5, colors.series3], [1, colors.up]],
        labels: { ...axisLabels, format: '{value:.2f}' }, title: { text: 'Sharpe', style: { color: colors.muted, fontSize: '10px', fontWeight: 'normal' } } },
      xAxis: { title: { text: 'Volatility (annualized)', style: { color: colors.muted, fontSize: '11px' } }, min: 0, max: maxVol,
        lineColor: colors.line, tickColor: colors.line, gridLineWidth: 1, gridLineColor: colors.grid, labels: { ...axisLabels, formatter() { return pct(Number(this.value)); } } },
      yAxis: { title: { text: 'Expected return (annualized)', style: { color: colors.muted, fontSize: '11px' } }, gridLineColor: colors.grid,
        labels: { ...axisLabels, formatter() { return pct(Number(this.value)); } } },
      tooltip: { backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink }, useHTML: false,
        formatter() {
          const point = this as unknown as { x: number; y: number; series: { name: string }; options: { sharpe?: number | null; name?: string } };
          return tooltip(point.options.name ?? point.series.name, point.x, point.y, point.options.sharpe);
        } },
      plotOptions: { series: { animation: false, states: { inactive: { opacity: 1 } } }, scatter: { stickyTracking: false } },
      series: [
        { type: 'scatter', name: `Random portfolios (${random.count.toLocaleString()})`, colorKey: 'sharpe', turboThreshold: 0, boostThreshold: 0,
          marker: { radius: 2, symbol: 'circle' },
          data: random.volatility.map((vol, i) => ({ x: vol, y: random.expected_return[i], sharpe: random.sharpe[i] })) },
        { type: 'line', name: 'Efficient frontier', colorAxis: false, color: colors.ink, lineWidth: 2, marker: { enabled: false }, enableMouseTracking: true,
          data: result.frontier.filter(p => p.volatility !== null && p.expected_return !== null).map(p => ({ x: p.volatility as number, y: p.expected_return as number, sharpe: p.sharpe })) },
        ...(cml.slope !== null && cml.slope > 0 ? [{ type: 'line' as const, name: 'Capital market line', colorAxis: false as const, color: colors.series1, dashStyle: 'Dash' as const,
          lineWidth: 1, marker: { enabled: false }, enableMouseTracking: false, data: [{ x: 0, y: cml.risk_free }, { x: cmlEnd, y: cml.risk_free + cml.slope * cmlEnd }] }] : []),
        { type: 'scatter', name: 'Single assets', colorAxis: false, color: colors.series2, marker: { symbol: 'circle', radius: 4, lineWidth: 1, lineColor: colors.surface },
          dataLabels: { enabled: true, format: '{point.name}', style: { color: colors.muted, textOutline: 'none', fontWeight: 'normal', fontSize: '10px' } },
          data: result.assets.map(a => ({ x: a.volatility ?? 0, y: a.expected_return ?? 0, name: a.symbol, sharpe: a.sharpe })) },
        ...MARKERS.filter(m => portfolios[m.key]).map(m => {
          const item = portfolios[m.key]!;
          return { type: 'scatter' as const, name: item.label, colorAxis: false as const, color: colors[m.color],
            marker: { symbol: m.symbol, radius: 7, lineWidth: 2, lineColor: colors.surface },
            data: [{ x: item.volatility ?? 0, y: item.expected_return ?? 0, sharpe: item.sharpe }] };
        }),
      ],
    } as ChartOptions;
  }, [result, colors]);
  return <div className="research-chart frontier-chart" role="figure" aria-label="Efficient frontier and random portfolios">
    <Chart options={options} containerProps={{ className: 'research-chart-container' }} />
  </div>;
}
