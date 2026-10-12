"use client";

import { memo, useMemo } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import { StockChart, type ChartOptions as StockOptions } from '@highcharts/react/Stock';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { useChartColors } from '../../lib/chart-theme';
import type { SymbolResult } from '../../lib/research';

/** Price with overlays and entry/exit markers, plus a lower pane for indicator blocks. */
export const SignalChart = memo(function SignalChart({ result }: { result: SymbolResult }) {
  const colors = useChartColors();
  const options = useMemo<StockOptions>(() => {
    const times = result.timestamps.map(value => Date.parse(`${value}T00:00:00Z`));
    const line = (values: (number | null)[]) => values.map((value, index) => [times[index], value]);
    const palette = [colors.series3, colors.series2, colors.up, colors.down, colors.series1];
    const labels = { style: { color: colors.muted, fontSize: '10px' } };
    const hasPanes = result.panes.length > 0;
    const button = { fill: 'none', stroke: 'none', style: { color: colors.muted, fontSize: '10px' }, states: { hover: { fill: colors.surface2 }, select: { fill: colors.surface2, style: { color: colors.series3 } } } };
    return {
      chart: { animation: false, backgroundColor: 'transparent', style: { fontFamily: colors.font } },
      title: { text: undefined },
      accessibility: { description: `${result.symbol} price, research overlays and signal markers` },
      rangeSelector: { selected: 5, inputEnabled: false, buttonTheme: button },
      navigator: { enabled: false }, scrollbar: { enabled: false },
      legend: { enabled: true, itemStyle: { color: colors.muted, fontWeight: 'normal', fontSize: '11px' }, itemHoverStyle: { color: colors.ink } },
      tooltip: { split: false, shared: true, valueDecimals: 3, backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink } },
      xAxis: { lineColor: colors.line, tickColor: colors.line, labels },
      yAxis: [
        { height: hasPanes ? '62%' : '100%', opposite: true, gridLineColor: colors.grid, labels, title: { text: undefined } },
        ...(hasPanes ? [{ top: '66%', height: '34%', offset: 0, opposite: true, gridLineColor: colors.grid, labels, title: { text: undefined } }] : []),
      ],
      plotOptions: { series: { animation: false, dataGrouping: { enabled: false }, lineWidth: 1.4, states: { hover: { lineWidthPlus: 0 } } } },
      series: [
        { type: 'line', id: 'price', name: `${result.symbol} close`, color: colors.series1, data: line(result.close) },
        ...result.overlays.map((overlay, index) => ({ type: 'line' as const, name: overlay.label, color: palette[index % palette.length], dashStyle: 'ShortDash' as const, data: line(overlay.values) })),
        { type: 'flags', name: 'Entries', onSeries: 'price', shape: 'squarepin', color: colors.up, fillColor: colors.up, style: { color: colors.surface }, y: 16,
          data: result.entries.map(index => ({ x: times[index], title: '▲', text: `Entry ${result.timestamps[index]}` })) },
        { type: 'flags', name: 'Exits', onSeries: 'price', shape: 'squarepin', color: colors.down, fillColor: colors.down, style: { color: colors.surface }, y: -30,
          data: result.exits.map(index => ({ x: times[index], title: '▼', text: `Exit ${result.timestamps[index]}` })) },
        ...result.panes.map((pane, index) => ({ type: 'line' as const, name: pane.label, yAxis: 1, color: palette[(index + 1) % palette.length], data: line(pane.values) })),
      ],
    };
  }, [result, colors]);
  return <div className="stock-chart" role="figure" aria-label={`${result.symbol} signal chart`}><StockChart options={options} containerProps={{ className: 'stock-chart-container' }} /></div>;
});

/** Column chart for decay curves, histograms and autocorrelation. */
export function ColumnChart({ title, categories, series, percent = false, band }: {
  title: string; categories: string[]; series: { label: string; values: (number | null)[]; tone?: 'series1' | 'series2' | 'series3' | 'up' | 'down' }[]; percent?: boolean; band?: number;
}) {
  const colors = useChartColors();
  const options = useMemo<ChartOptions>(() => {
    const scale = (value: number | null) => value === null ? null : percent ? value * 100 : value;
    const labels = { style: { color: colors.muted, fontSize: '10px' } };
    return {
      chart: { type: 'column', backgroundColor: 'transparent', animation: false, style: { fontFamily: colors.font }, spacing: [8, 8, 12, 8] },
      title: { text: undefined },
      accessibility: { description: title },
      legend: { enabled: series.length > 1, itemStyle: { color: colors.muted, fontWeight: 'normal', fontSize: '11px' } },
      xAxis: { categories, lineColor: colors.line, labels },
      yAxis: { title: { text: undefined }, gridLineColor: colors.grid, labels: { ...labels, format: percent ? '{value}%' : '{value}' },
        plotBands: band ? [{ from: -band, to: band, color: `${colors.series2}22` }] : undefined },
      tooltip: { valueDecimals: 3, valueSuffix: percent ? '%' : '', backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink } },
      plotOptions: { column: { borderWidth: 0, animation: false, groupPadding: 0.1 } },
      series: series.map(item => ({ type: 'column', name: item.label, color: colors[item.tone ?? 'series1'], negativeColor: item.tone ? undefined : colors.down, data: item.values.map(scale) })),
    };
  }, [title, categories, series, percent, band, colors]);
  return <div className="research-chart" role="figure" aria-label={title}><Chart options={options} containerProps={{ className: 'research-chart-container small' }} /></div>;
}
