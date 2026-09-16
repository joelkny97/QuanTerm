"use client";

import { useMemo } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';

interface Series {
  label: string;
  values: (number | null)[];
  color: string;
  dashed?: boolean;
}

/** Shared Highcharts renderer for prices, equity, and drawdown reports. */
export function HighchartsChart({ labels, series, title, unit = 'price' }: {
  labels: string[];
  series: Series[];
  title: string;
  unit?: 'price' | 'percent';
}) {
  const options = useMemo<ChartOptions>(() => {
    const format = (value: number) => unit === 'percent'
      ? `${value.toFixed(2)}%`
      : value.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
    return {
      chart: { type: 'line', backgroundColor: 'transparent', animation: false, style: { fontFamily: 'Arial, Helvetica, sans-serif' }, spacing: [8, 8, 12, 8] },
      title: { text: undefined },
      accessibility: { description: title },
      legend: { align: 'left', verticalAlign: 'top', itemStyle: { color: '#71808d', fontSize: '11px', fontWeight: 'normal' }, symbolWidth: 20 },
      xAxis: { categories: [...labels], crosshair: true, tickPixelInterval: 110, lineColor: '#e5eaee', labels: { style: { color: '#71808d', fontSize: '10px' } } },
      yAxis: {
        title: { text: undefined },
        max: unit === 'percent' ? 0 : null,
        gridLineColor: '#edf0f3',
        labels: { style: { color: '#71808d', fontSize: '10px' }, formatter() { return format(Number(this.value)); } },
      },
      tooltip: { shared: true, valueDecimals: 2, valuePrefix: unit === 'price' ? '$' : '', valueSuffix: unit === 'percent' ? '%' : '' },
      plotOptions: { series: { animation: false, connectNulls: false, lineWidth: 2, marker: { enabled: labels.length === 1, radius: 3 }, states: { hover: { lineWidthPlus: 0 } } } },
      // Copy inputs because the chart library may mutate data during updates.
      // Convert fractional drawdown to percentage points for consistent tooltips.
      series: series.map(item => ({
        type: 'line', name: item.label, color: item.color,
        dashStyle: item.dashed ? 'Dash' : 'Solid',
        data: item.values.map(value => value === null ? null : unit === 'percent' ? value * 100 : value),
      })),
    };
  }, [labels, series, title, unit]);

  return <div className="research-chart" role="figure" aria-label={title}>
    <Chart options={options} containerProps={{ className: 'research-chart-container' }} />
  </div>;
}
