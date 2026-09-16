"use client";


import { useState } from "react";
import type { Report } from "../lib/types";
import { HighchartsChart } from './highcharts-chart';

export function EquityChart({ report }: { report: Report }) {
  const [mode, setMode] = useState<"equity" | "drawdown">("equity");
  const { curves } = report;
  return <section className="panel chart-panel">
    <div className="panel-heading"><div><h2>Performance</h2><p>Same data, costs and allocation cap</p></div>
      <div className="segmented" aria-label="Chart view">
        <button type="button" aria-pressed={mode === "equity"} onClick={() => setMode("equity")}>Equity</button>
        <button type="button" aria-pressed={mode === "drawdown"} onClick={() => setMode("drawdown")}>Drawdown</button>
      </div>
    </div>
    <HighchartsChart title={`${mode === 'equity' ? 'Equity' : 'Drawdown'} comparison for ${report.manifest.config.symbol}`} unit={mode === 'equity' ? 'price' : 'percent'} labels={curves.timestamps.map(value => value.slice(0, 10))} series={[
      { label: 'Strategy', values: mode === 'equity' ? curves.equity : curves.drawdown.map(value => -value), color: '#16755f' },
      { label: 'Buy & hold', values: mode === 'equity' ? curves.benchmark_equity : curves.benchmark_drawdown.map(value => -value), color: '#94a3b8', dashed: true },
    ]} />
  </section>;
}
