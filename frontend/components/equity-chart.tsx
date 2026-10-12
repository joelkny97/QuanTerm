"use client";

import { useMemo, useState } from "react";
import type { Report } from "../lib/types";
import { HighchartsChart } from './highcharts-chart';
import { Panel } from './ui/panel';

export function EquityChart({ report }: { report: Report }) {
  const [mode, setMode] = useState<"equity" | "drawdown">("equity");
  const { curves } = report;
  const labels = useMemo(() => curves.timestamps.map(value => value.slice(0, 10)), [curves]);
  const series = useMemo(() => mode === 'equity'
    ? [{ label: 'Strategy', values: curves.equity, color: 'series1' as const }, { label: 'Buy & hold', values: curves.benchmark_equity, color: 'series2' as const, dashed: true }]
    : [{ label: 'Strategy', values: curves.drawdown.map(value => -value), color: 'series1' as const }, { label: 'Buy & hold', values: curves.benchmark_drawdown.map(value => -value), color: 'series2' as const, dashed: true }],
  [curves, mode]);
  return <Panel className="chart-panel" title="Performance" subtitle="Same data, costs and allocation cap" actions={
    <div className="segmented" aria-label="Chart view">
      <button type="button" aria-pressed={mode === "equity"} onClick={() => setMode("equity")}>Equity</button>
      <button type="button" aria-pressed={mode === "drawdown"} onClick={() => setMode("drawdown")}>Drawdown</button>
    </div>}>
    <HighchartsChart title={`${mode === 'equity' ? 'Equity' : 'Drawdown'} comparison for ${report.manifest.config.symbol}`} unit={mode === 'equity' ? 'price' : 'percent'} labels={labels} series={series} />
  </Panel>;
}
