"use client";
import { memo, useMemo } from 'react';
import { StockChart as Chart, type ChartOptions } from '@highcharts/react/Stock';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import { useChartColors } from '../lib/chart-theme';
import type { MarketRow } from '../lib/types';

export const StockChart = memo(function StockChart({ rows, symbol, observations = false, intraday = false, intervalSeconds = 60 }: { rows: MarketRow[]; symbol: string; observations?: boolean; intraday?: boolean; intervalSeconds?: number }) {
  const colors = useChartColors();
  const options = useMemo<ChartOptions>(() => {
    const bars = rows.map(row => ({ time: Date.parse(String(row.timestamp)), row }))
      .filter(({time, row}) => Number.isFinite(time) && ['open', 'high', 'low', 'close'].every(key => typeof row[key] === 'number' && Number.isFinite(row[key])))
      .sort((a, b) => a.time - b.time);
    const volumeName = 'Traded volume';
    const minutes = observations || intraday;
    const labels = { style: { color: colors.muted, fontSize: '10px' } };
    const axisTitle = (text: string) => ({ text, style: { color: colors.muted, fontSize: '10px' } });
    const button = { fill: 'none', stroke: 'none', style: { color: colors.muted, fontSize: '10px' }, states: { hover: { fill: colors.surface2, style: { color: colors.ink } }, select: { fill: colors.surface2, style: { color: colors.series3, fontWeight: '600' } }, disabled: { style: { color: colors.line } } } };
    return {
      chart: { animation: false, backgroundColor: 'transparent', style: { fontFamily: colors.font }, zooming: { type: 'x' }, panning: { enabled: true, type: 'x' }, panKey: 'shift' },
      title: { text: undefined },
      accessibility: { description: `${symbol} OHLCV candlesticks with ${volumeName}` },
      rangeSelector: { selected: minutes ? 3 : 4, inputEnabled: false, buttonTheme: button, labelStyle: { color: colors.muted }, buttons: minutes ? [
        {type: 'minute', count: 5, text: '5m'}, {type: 'minute', count: 15, text: '15m'},
        {type: 'hour', count: 1, text: '1h'}, {type: 'all', text: 'All'},
      ] : [
        {type: 'month', count: 1, text: '1m'}, {type: 'month', count: 3, text: '3m'},
        {type: 'month', count: 6, text: '6m'}, {type: 'year', count: 1, text: '1y'}, {type: 'all', text: 'All'},
      ] },
      navigator: { enabled: true, maskFill: `${colors.series1}22`, outlineColor: colors.line, handles: { backgroundColor: colors.surface2, borderColor: colors.muted }, series: { color: colors.series1, lineColor: colors.series1 }, xAxis: { gridLineColor: colors.grid, labels } },
      scrollbar: { enabled: true, barBackgroundColor: colors.surface2, barBorderColor: colors.line, buttonBackgroundColor: colors.surface2, buttonBorderColor: colors.line, buttonArrowColor: colors.muted, trackBackgroundColor: 'transparent', trackBorderColor: colors.line },
      xAxis: { type: 'datetime', lineColor: colors.line, tickColor: colors.line, gridLineColor: colors.grid, labels, ...(minutes ? { ordinal: false, minRange: 5 * 60 * 1000, overscroll: intervalSeconds * 1000, tickPixelInterval: 120 } : {}) },
      yAxis: [
        { height: observations ? '58%' : '68%', title: axisTitle('Price (USD)'), opposite: true, minPadding: 0.1, maxPadding: 0.1, gridLineColor: colors.grid, labels },
        { top: observations ? '63%' : '73%', height: observations ? '17%' : '27%', offset: 0, title: axisTitle(volumeName), opposite: true, min: 0, gridLineColor: colors.grid, labels },
        ...(observations ? [{ top: '84%', height: '16%', offset: 0, title: axisTitle('Live updates'), opposite: true, min: 0, gridLineColor: colors.grid, labels }] : []),
      ],
      tooltip: { split: true, backgroundColor: colors.surface2, borderColor: colors.line, style: { color: colors.ink } },
      plotOptions: { candlestick: { maxPointWidth: minutes ? 14 : 40, ...(minutes ? {pointRange: intervalSeconds * 1000} : {}) }, column: { maxPointWidth: minutes ? 14 : 40, borderWidth: 0 }, series: { animation: false, dataGrouping: { enabled: false } } },
      series: [
        { type: 'candlestick', id: 'price', name: symbol, color: colors.down, upColor: colors.up, lineColor: colors.down, upLineColor: colors.up,
          data: bars.map(({time, row}) => [time, row.open as number, row.high as number, row.low as number, row.close as number]), tooltip: { valueDecimals: 2 } },
        { type: 'column', name: volumeName, yAxis: 1, showInNavigator: false,
          data: bars.map(({time, row}) => ({ x: time, y: typeof row.volume === 'number' ? row.volume : null, color: Number(row.close) >= Number(row.open) ? colors.upVolume : colors.downVolume })), tooltip: { valueDecimals: 0 } },
        ...(observations ? [{ type: 'column' as const, name: 'Received live updates', yAxis: 2, showInNavigator: false, color: colors.series1,
          data: bars.map(({time, row}) => [time, typeof row.tick_count === 'number' ? row.tick_count : null]), tooltip: { valueDecimals: 0 } }] : []),
      ],
    };
  }, [rows, symbol, observations, intraday, intervalSeconds, colors]);
  return <div role="figure" aria-label={`${symbol} OHLCV candlesticks`} className="stock-chart"><Chart options={options} containerProps={{className: 'stock-chart-container'}} /></div>;
});
