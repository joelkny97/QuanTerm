"use client";
import { useMemo } from 'react';
import { StockChart as Chart, type ChartOptions } from '@highcharts/react/Stock';
import 'highcharts/es-modules/masters/modules/accessibility.src.js';
import type { MarketRow } from '../lib/types';

export function StockChart({ rows, symbol }: { rows: MarketRow[]; symbol: string }) {
  const options = useMemo<ChartOptions>(() => {
    const bars = rows.map(row => ({ time: Date.parse(String(row.timestamp)), row }))
      .filter(({time, row}) => Number.isFinite(time) && ['open', 'high', 'low', 'close'].every(key => typeof row[key] === 'number' && Number.isFinite(row[key])))
      .sort((a, b) => a.time - b.time);
    return {
      chart: { animation: false, backgroundColor: 'transparent' },
      title: { text: undefined },
      accessibility: { description: `${symbol} OHLCV candlesticks with volume` },
      rangeSelector: { selected: 4, inputEnabled: false, buttons: [
        {type: 'month', count: 1, text: '1m'}, {type: 'month', count: 3, text: '3m'},
        {type: 'month', count: 6, text: '6m'}, {type: 'year', count: 1, text: '1y'}, {type: 'all', text: 'All'},
      ] },
      navigator: { enabled: true }, scrollbar: { enabled: true },
      xAxis: { type: 'datetime' },
      yAxis: [
        { height: '68%', title: { text: 'Price (USD)' }, opposite: true },
        { top: '73%', height: '27%', offset: 0, title: { text: 'Volume' }, opposite: true, min: 0 },
      ],
      tooltip: { split: true },
      plotOptions: { series: { animation: false, dataGrouping: { enabled: false } } },
      series: [
        { type: 'candlestick', id: 'price', name: symbol, color: '#be554b', upColor: '#16755f', lineColor: '#be554b', upLineColor: '#16755f',
          data: bars.map(({time, row}) => [time, row.open as number, row.high as number, row.low as number, row.close as number]), tooltip: { valueDecimals: 2 } },
        { type: 'column', name: 'Volume', yAxis: 1, showInNavigator: false,
          data: bars.map(({time, row}) => ({ x: time, y: typeof row.volume === 'number' ? row.volume : null, color: Number(row.close) >= Number(row.open) ? '#84b6a9' : '#d8a19b' })), tooltip: { valueDecimals: 0 } },
      ],
    };
  }, [rows, symbol]);
  return <div role="figure" aria-label={`${symbol} OHLCV candlesticks`} className="stock-chart"><Chart options={options} containerProps={{className: 'stock-chart-container'}} /></div>;
}
