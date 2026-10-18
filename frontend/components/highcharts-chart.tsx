"use client";

import { useMemo } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { useChartColors, type ChartColors } from '../lib/chart-theme';

export type SeriesColor = 'series1' | 'series2' | 'series3' | 'up' | 'down';

interface Series {
  label: string;
  values: (number | null)[];
  color: SeriesColor;
  dashed?: boolean;
}

/** Shared Highcharts renderer for prices, equity, and drawdown reports. */
export function HighchartsChart({ labels, series, title, unit = 'price' }: {
  labels: string[];
  series: Series[];
  title: string;
  /** percent: drawdowns (axis capped at 0); return: signed percentages; number: plain values such as ratios. */
  unit?: 'price' | 'percent' | 'return' | 'number';
}) {
  const colors: ChartColors = useChartColors();
  const options = useMemo<ChartOptions>(() => {
    const percentLike = unit === 'percent' || unit === 'return';
    const format = (value: number) => percentLike
      ? `${value.toFixed(2)}%`
      : unit === 'number' ? value.toLocaleString('en-US', { maximumFractionDigits: 2 })
      : value.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
    const axisLabels = { style: { color: colors.muted, fontSize: '10px' } };
    return {
      chart: { type: 'line', backgroundColor: 'transparent', animation: false, style: { fontFamily: colors.font }, spacing: [8, 8, 12, 8] },
      title: { text: undefined },
      accessibility: { description: title },
      legend: { align: 'left', verticalAlign: 'top', itemStyle: { color: colors.muted, fontSize: '11px', fontWeight: 'normal' }, itemHoverStyle: { color: colors.ink }, symbolWidth: 20 },
      xAxis: { categories: [...labels], crosshair: { color: colors.line }, tickPixelInterval: 110, lineColor: colors.line, tickColor: colors.line, labels: axisLabels },
      yAxis: {
        title: { text: undefined },
        max: unit === 'percent' ? 0 : null,
        gridLineColor: colors.grid,
        labels: { ...axisLabels, formatter() { return format(Number(this.value)); } },
      },
      tooltip: {
        shared: true, valueDecimals: 2, valuePrefix: unit === 'price' ? '$' : '', valueSuffix: percentLike ? '%' : '',
        backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink },
      },
      plotOptions: { series: { animation: false, connectNulls: false, lineWidth: 1.6, marker: { enabled: labels.length === 1, radius: 3 }, states: { hover: { lineWidthPlus: 0 } } } },
      // Copy inputs because the chart library may mutate data during updates.
      // Convert fractional drawdown to percentage points for consistent tooltips.
      series: series.map(item => ({
        type: 'line', name: item.label, color: colors[item.color],
        dashStyle: item.dashed ? 'Dash' : 'Solid',
        data: item.values.map(value => value === null ? null : percentLike ? value * 100 : value),
      })),
    };
  }, [labels, series, title, unit, colors]);

  return <div className="research-chart" role="figure" aria-label={title}>
    <Chart options={options} containerProps={{ className: 'research-chart-container' }} />
  </div>;
}
