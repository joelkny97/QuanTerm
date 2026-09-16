"use client";
import { memo, useMemo } from 'react';
import { StockChart as Chart, type ChartOptions } from '@highcharts/react/Stock';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import type { MarketRow } from '../lib/types';

export const StockChart = memo(function StockChart({ rows, symbol, observations = false, intervalSeconds = 60 }: { rows: MarketRow[]; symbol: string; observations?: boolean; intervalSeconds?: number }) {
  const options = useMemo<ChartOptions>(() => {
    const bars = rows.map(row => ({ time: Date.parse(String(row.timestamp)), row }))
      .filter(({time, row}) => Number.isFinite(time) && ['open', 'high', 'low', 'close'].every(key => typeof row[key] === 'number' && Number.isFinite(row[key])))
      .sort((a, b) => a.time - b.time);
    const volumeName = 'Traded volume';
    return {
      chart: { animation: false, backgroundColor: 'transparent', zooming: { type: 'x' }, panning: { enabled: true, type: 'x' }, panKey: 'shift' },
      title: { text: undefined },
      accessibility: { description: `${symbol} OHLCV candlesticks with ${volumeName}` },
      rangeSelector: { selected: observations ? 3 : 4, inputEnabled: false, buttons: observations ? [
        {type: 'minute', count: 5, text: '5m'}, {type: 'minute', count: 15, text: '15m'},
        {type: 'hour', count: 1, text: '1h'}, {type: 'all', text: 'All'},
      ] : [
        {type: 'month', count: 1, text: '1m'}, {type: 'month', count: 3, text: '3m'},
        {type: 'month', count: 6, text: '6m'}, {type: 'year', count: 1, text: '1y'}, {type: 'all', text: 'All'},
      ] },
      navigator: { enabled: true }, scrollbar: { enabled: true },
      xAxis: { type: 'datetime', ...(observations ? { ordinal: false, minRange: 5 * 60 * 1000, overscroll: intervalSeconds * 1000, tickPixelInterval: 120 } : {}) },
      yAxis: [
        { height: observations ? '58%' : '68%', title: { text: 'Price (USD)' }, opposite: true, minPadding: 0.1, maxPadding: 0.1 },
        { top: observations ? '63%' : '73%', height: observations ? '17%' : '27%', offset: 0, title: { text: volumeName }, opposite: true, min: 0 },
        ...(observations ? [{ top: '84%', height: '16%', offset: 0, title: { text: 'Live updates' }, opposite: true, min: 0 }] : []),
      ],
      tooltip: { split: true },
      plotOptions: { candlestick: { maxPointWidth: observations ? 14 : 40, ...(observations ? {pointRange: intervalSeconds * 1000} : {}) }, column: { maxPointWidth: observations ? 14 : 40 }, series: { animation: false, dataGrouping: { enabled: false } } },
      series: [
        { type: 'candlestick', id: 'price', name: symbol, color: '#be554b', upColor: '#16755f', lineColor: '#be554b', upLineColor: '#16755f',
          data: bars.map(({time, row}) => [time, row.open as number, row.high as number, row.low as number, row.close as number]), tooltip: { valueDecimals: 2 } },
        { type: 'column', name: volumeName, yAxis: 1, showInNavigator: false,
          data: bars.map(({time, row}) => ({ x: time, y: typeof row.volume === 'number' ? row.volume : null, color: Number(row.close) >= Number(row.open) ? '#84b6a9' : '#d8a19b' })), tooltip: { valueDecimals: 0 } },
        ...(observations ? [{ type: 'column' as const, name: 'Received live updates', yAxis: 2, showInNavigator: false, color: '#5687ab',
          data: bars.map(({time, row}) => [time, typeof row.tick_count === 'number' ? row.tick_count : null]), tooltip: { valueDecimals: 0 } }] : []),
      ],
    };
  }, [rows, symbol, observations, intervalSeconds]);
  return <div role="figure" aria-label={`${symbol} OHLCV candlesticks`} className="stock-chart"><Chart options={options} containerProps={{className: 'stock-chart-container'}} /></div>;
});
