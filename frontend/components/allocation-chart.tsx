"use client";

import { useMemo } from 'react';
import { Chart, type ChartOptions } from '@highcharts/react';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { useChartColors } from '../lib/chart-theme';

/** Donut of portfolio weights. Slices are positive values (market value or cash). */
export function AllocationChart({ title, slices }: { title: string; slices: { name: string; value: number }[] }) {
  const colors = useChartColors();
  const options = useMemo<ChartOptions>(() => {
    const palette = [colors.series1, colors.series3, colors.up, colors.series2, colors.down];
    return {
      chart: { type: 'pie', backgroundColor: 'transparent', animation: false, style: { fontFamily: colors.font } },
      title: { text: undefined },
      accessibility: { description: title, point: { valueSuffix: ' USD' } },
      tooltip: { pointFormat: '<b>{point.percentage:.1f}%</b> · ${point.y:,.2f}', backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink } },
      legend: { itemStyle: { color: colors.muted, fontWeight: 'normal', fontSize: '11px' }, itemHoverStyle: { color: colors.ink } },
      plotOptions: { pie: { innerSize: '62%', borderColor: colors.surface, borderWidth: 2, showInLegend: true, animation: false,
        dataLabels: { enabled: true, format: '{point.name} {point.percentage:.1f}%', style: { color: colors.muted, textOutline: 'none', fontWeight: 'normal', fontSize: '11px' } } } },
      series: [{ type: 'pie', name: 'Weight', data: slices.filter(slice => slice.value > 0).map((slice, index) => ({ name: slice.name, y: slice.value, color: palette[index % palette.length] })) }],
    };
  }, [slices, title, colors]);
  return <div className="research-chart" role="figure" aria-label={title}>
    <Chart options={options} containerProps={{ className: 'research-chart-container' }} />
  </div>;
}
