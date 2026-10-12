"use client";

import { useMemo } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/highcharts-more.src.js';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { useChartColors } from '../../lib/chart-theme';

type Values = (number | null)[];

/** History line, median path and nested uncertainty bands (outer then inner). */
export function FanChart({ title, labels, history, median, bands, unit = 'price' }: {
  title: string; labels: string[]; history?: Values; median: Values;
  bands: { label: string; low: Values; high: Values; opacity: number }[]; unit?: 'price' | 'multiple';
}) {
  const colors = useChartColors();
  const options = useMemo<ChartOptions>(() => {
    const offset = history ? history.length : 0;
    const axisLabels = { style: { color: colors.muted, fontSize: '10px' } };
    const format = (value: number) => unit === 'multiple' ? `${((value - 1) * 100).toFixed(0)}%` : value.toLocaleString('en-US', { maximumFractionDigits: 2 });
    const pad = <T,>(values: T[]): (T | null)[] => [...Array(offset).fill(null), ...values];
    const alpha = (opacity: number) => `${colors.series1}${Math.round(opacity * 255).toString(16).padStart(2, '0')}`;
    return {
      chart: { backgroundColor: 'transparent', animation: false, style: { fontFamily: colors.font }, spacing: [8, 8, 12, 8] },
      title: { text: undefined },
      accessibility: { description: title },
      legend: { itemStyle: { color: colors.muted, fontWeight: 'normal', fontSize: '11px' }, itemHoverStyle: { color: colors.ink } },
      xAxis: { categories: labels, lineColor: colors.line, tickColor: colors.line, labels: axisLabels, tickPixelInterval: 110,
        plotLines: offset ? [{ value: offset - 1, color: colors.line, dashStyle: 'Dash', width: 1 }] : undefined },
      yAxis: { title: { text: undefined }, gridLineColor: colors.grid, labels: { ...axisLabels, formatter() { return format(Number(this.value)); } } },
      tooltip: { shared: true, valueDecimals: 3, backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink } },
      plotOptions: { series: { animation: false, marker: { enabled: false } } },
      series: [
        ...(history ? [{ type: 'line' as const, name: 'History', color: colors.series2, data: [...history, ...Array(median.length).fill(null)] }] : []),
        ...bands.map(band => ({ type: 'arearange' as const, name: band.label, color: alpha(band.opacity), fillColor: alpha(band.opacity), lineWidth: 0,
          data: pad(band.low.map((low, i) => (low === null || band.high[i] === null ? null : [low, band.high[i] as number]))) as [number, number][] })),
        { type: 'line', name: 'Median', color: colors.series1, lineWidth: 2, data: pad(median) },
      ],
    };
  }, [title, labels, history, median, bands, unit, colors]);
  return <div className="research-chart" role="figure" aria-label={title}><Chart options={options} containerProps={{ className: 'research-chart-container' }} /></div>;
}
