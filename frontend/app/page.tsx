"use client";


import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import type { Dataset } from "../lib/dataset";
const HomeLiveData = dynamic(() => import("../components/market-data-page").then(module => module.MarketDataPage), {loading: () => <p className="fineprint">Loading live-data controls…</p>});
import { SavedStrategyPicker, type SavedStrategy } from "../components/saved-strategies";
import { strategyDocs } from "../lib/strategies";
import { TickerTape } from "../components/ticker-tape";
import { EquityChart } from "../components/equity-chart";
import { WorkspaceHeader } from "../components/workspace-header";
import { DATASET_KEY } from "../lib/dataset";
import { api, pause } from "../lib/api";
import { parseMarketData, SAMPLE_CSV } from "../lib/data";
import type { Job, Report, ResearchConfig } from "../lib/types";

const money = (value: number) => value.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 });
const percent = (value: number | null) => value === null ? "—" : `${(value * 100).toFixed(2)}%`;
const strategyName = (value: string) => strategyDocs.find(item => item.id === value)?.name ?? value;

const initial: ResearchConfig = {
  symbol: "DEMO", strategy: "moving_average", fast: 2, slow: 3, lookback: 20, bollinger_entry: 2, bollinger_exit: 0, rsi_entry: 30, rsi_exit: 70, initial_cash: 10000,
  commission_bps: 5, slippage_bps: 5, max_weight: 1, periods_per_year: 252,
  risk_free_per_period: 0, exchange_timezone: "America/New_York",
};

function Metric({ label, value, detail, positive }: { label: string; value: string; detail: string; positive?: boolean }) {
  return <article className="metric"><span>{label}</span><strong className={positive === undefined ? "" : positive ? "positive" : "negative"}>{value}</strong><small>{detail}</small></article>;
}

export default function ResearchPage() {
  const [view, setView] = useState<"research" | "live">("research");
  const [savedStrategy,setSavedStrategy] = useState<SavedStrategy|null>(null);
  const [config, setConfig] = useState(initial);
  const [rawData, setRawData] = useState(SAMPLE_CSV);
  const [dataName, setDataName] = useState("Synthetic sample");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [reportId, setReportId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const parsed = useMemo(() => {
    try { return { rows: parseMarketData(rawData), error: "" }; }
    catch (error) { return { rows: [], error: error instanceof Error ? error.message : "Invalid data." }; }
  }, [rawData]);

  async function refresh() {
    try {
      const result = await api<{ jobs: Job[] }>("v1/jobs");
      setJobs(result.jobs);
    } catch { /* Header reports API connectivity. */ }
  }

  useEffect(() => {
    if (window.location.hash === "#live-data") setView("live");
    try {
      const saved = sessionStorage.getItem(DATASET_KEY);
      if (saved) {
        const dataset = JSON.parse(saved);
        const text = JSON.stringify(dataset.rows);
        const rows = parseMarketData(text);
        setRawData(text); setDataName(String(dataset.name));
        setConfig(current => ({ ...current, symbol: String(rows[0].symbol), fast: 20, slow: 50 }));
        sessionStorage.removeItem(DATASET_KEY);
      }
    } catch { setError("Unable to load the fetched dataset. Return to the data page and fetch again."); }
    let active = true;
    api<{ jobs: Job[] }>("v1/jobs").then(result => {
      if (active) { setJobs(result.jobs); }
    }).catch(() => {});
    return () => { active = false; controller.current?.abort(); };
  }, []);

  function update<K extends keyof ResearchConfig>(key: K, value: ResearchConfig[K]) {
    setConfig(current => ({ ...current, [key]: value }));
  }

  async function watchJob(jobId: string, signal: AbortSignal) {
    setSelectedId(jobId);
    for (let attempts = 0; attempts < 120; attempts++) {
      const job = await api<Job>(`v1/jobs/${jobId}`, { signal });
      setStatus(job.status === "queued" ? "Queued for research…" : "Running backtest…");
      if (job.status === "failed") throw new Error(job.error || "The backtest failed.");
      if (job.status === "succeeded") {
        const result = await api<Report>(`v1/runs/${jobId}`, { signal });
        setReport(result); setReportId(jobId); setStatus("Run complete");
        return;
      }
      await pause(750, signal);
    }
    throw new Error("This run is still active. Open it in Recent runs to check again.");
  }

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (parsed.error) { setError(parsed.error); return; }
    if (config.fast >= config.slow) { setError("The fast window must be smaller than the slow window."); return; }
    controller.current?.abort();
    const abort = new AbortController(); controller.current = abort;
    setBusy(true); setError(""); setStatus("Submitting backtest…");
    try {
      const job = await api<Job>("v1/backtests/jobs", { method: "POST", signal: abort.signal, body: JSON.stringify({ rows: parsed.rows, config: {...config,...(savedStrategy?{strategy_id:savedStrategy.id}:{})} }) });
      await refresh();
      await watchJob(job.id, abort.signal);
    } catch (error) {
      if (!abort.signal.aborted) { setError(error instanceof Error ? error.message : "Unable to run backtest."); setStatus(""); }
    } finally { if (!abort.signal.aborted) { setBusy(false); await refresh(); } }
  }

  async function openJob(job: Job) {
    controller.current?.abort(); const abort = new AbortController(); controller.current = abort;
    setBusy(true); setError("");
    try { await watchJob(job.id, abort.signal); }
    catch (error) { if (!abort.signal.aborted) { setError(error instanceof Error ? error.message : "Unable to open run."); setStatus(""); } }
    finally { if (!abort.signal.aborted) { setBusy(false); await refresh(); } }
  }

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      if (file.size > 900_000) throw new Error("Use a data file under 900 KB.");
      const text = await file.text(); const rows = parseMarketData(text);
      setRawData(text); setDataName(file.name); setError("");
      if (typeof rows[0].symbol === "string") update("symbol", rows[0].symbol.toUpperCase());
    } catch (error) { setError(error instanceof Error ? error.message : "Unable to import this file."); }
    event.target.value = "";
  }

  function download() {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = `quanterm-${report.manifest.config.symbol}-${reportId || "run"}.json`;
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function useLiveDataset(dataset: Dataset) {
    setRawData(JSON.stringify(dataset.rows));
    setDataName(`${dataset.provider} · ${dataset.symbol} · completed daily bars`);
    setConfig(current => ({...current, symbol: dataset.symbol, fast: 20, slow: 50}));
    setReport(null); setReportId(null); setSelectedId(null); setError(""); setStatus("");
    setView("research");
    window.history.replaceState(null, "", "/");
  }

  const finalBook = report?.snapshots.at(-1);
  return <>
    <WorkspaceHeader />
    <TickerTape />
    <main>
      <div className="page-heading"><div><span className="eyebrow">QUANTITATIVE WORKSPACE</span><h1>Strategy research</h1><p>Test an idea. Understand the trades behind the result.</p></div><span className="scope-tag">USD · Long-only</span></div>
      <div className="home-views" aria-label="Home workspace view"><button className="secondary" aria-pressed={view === 'research'} disabled={busy} onClick={() => {setView('research'); window.history.replaceState(null, '', '/');}}>Strategy research</button><button className="secondary" aria-pressed={view === 'live'} disabled={busy} onClick={() => {setView('live'); window.history.replaceState(null, '', '/#live-data');}}>Live data</button></div>
      {view === 'live' ? <HomeLiveData mode="live" embedded onUseDataset={useLiveDataset} /> : <div className="research-layout">
        <aside>
          <section className="panel config-panel"><div className="panel-heading"><h2>Configure a backtest</h2><span className="step-tag">01</span></div>
            <form className="form-body" onSubmit={run}>
              <SavedStrategyPicker value={savedStrategy?.id||''} onChange={setSavedStrategy} mode="single" disabled={busy}/><Link href="/strategies">Create or manage saved strategies →</Link>
              <fieldset disabled={!!savedStrategy} style={{border:0,padding:0,margin:0}}><label>Strategy<select value={config.strategy} onChange={e => update("strategy", e.target.value as ResearchConfig["strategy"])}>{strategyDocs.filter(s=>!s.id.startsWith('pair_')).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
              </fieldset><div className="field-pair"><label>Symbol<input value={config.symbol} required maxLength={20} onChange={e => update("symbol", e.target.value.toUpperCase())} /></label><label>Initial capital <span>USD</span><input type="number" min="1" step="any" required value={config.initial_cash} onChange={e => update("initial_cash", Number(e.target.value))} /></label></div>
              {!savedStrategy && <><Link href={`/strategies/${config.strategy}`}>How this strategy works →</Link>
              {['donchian', 'bollinger', 'rsi'].includes(config.strategy) && <label>Lookback (bars)<input type="number" min="2" max="2000" value={config.lookback} onChange={e => update('lookback', Number(e.target.value))} /></label>}
              {config.strategy === 'bollinger' && <div className="field-pair"><label>Entry z-score<input type="number" step="0.1" value={config.bollinger_entry} onChange={e => update('bollinger_entry', Number(e.target.value))} /></label><label>Exit z-score<input type="number" step="0.1" value={config.bollinger_exit} onChange={e => update('bollinger_exit', Number(e.target.value))} /></label></div>}
              {config.strategy === 'rsi' && <div className="field-pair"><label>RSI entry<input type="number" value={config.rsi_entry} onChange={e => update('rsi_entry', Number(e.target.value))} /></label><label>RSI exit<input type="number" value={config.rsi_exit} onChange={e => update('rsi_exit', Number(e.target.value))} /></label></div>}
              <div className="field-pair"><label>Fast window <span>bars</span><input type="number" min="1" max="1999" required disabled={config.strategy === "buy_and_hold"} value={config.fast} onChange={e => update("fast", Number(e.target.value))} /></label><label>Slow window <span>bars</span><input type="number" min="2" max="2000" required disabled={config.strategy === "buy_and_hold"} value={config.slow} onChange={e => update("slow", Number(e.target.value))} /></label></div>
              </>}<div className="form-divider" />
              <div className="section-label">EXECUTION &amp; RISK</div>
              <div className="field-pair"><label>Commission <span>bps</span><input type="number" min="0" max="9999" step="0.1" required value={config.commission_bps} onChange={e => update("commission_bps", Number(e.target.value))} /></label><label>Slippage <span>bps</span><input type="number" min="0" max="9999" step="0.1" required value={config.slippage_bps} onChange={e => update("slippage_bps", Number(e.target.value))} /></label></div>
              <label>Maximum allocation <span>%</span><input type="number" min="0" max="100" step="0.1" required value={Number((config.max_weight * 100).toFixed(6))} onChange={e => update("max_weight", Number(e.target.value) / 100)} /></label>
              <details className="data-details"><summary>Advanced research settings</summary><div className="advanced-fields"><label>Periods per year<input type="number" min="1" required value={config.periods_per_year} onChange={e => update("periods_per_year", Number(e.target.value))} /></label><label>Risk-free return per period <span>decimal</span><input type="number" min="-0.999" step="any" value={config.risk_free_per_period} onChange={e => update("risk_free_per_period", Number(e.target.value))} /></label><label>Exchange timezone<input required value={config.exchange_timezone} onChange={e => update("exchange_timezone", e.target.value)} /></label></div></details>
              <div className="form-divider" /><div className="section-label">MARKET DATA</div>
              <div className="data-source"><span className="file-symbol" aria-hidden="true">▤</span><div><strong title={dataName}>{dataName}</strong><small>{parsed.rows.length} daily bars · CSV / JSON</small></div><button type="button" className="text-button" onClick={() => fileInput.current?.click()}>Import</button></div>
              <input ref={fileInput} type="file" accept=".csv,.json,text/csv,application/json" aria-label="Import market data" className="visually-hidden" onChange={importFile} />
              <details className="data-details"><summary>View or paste data</summary><label className="visually-hidden" htmlFor="market-data">Market data CSV or JSON</label><textarea id="market-data" value={rawData} spellCheck={false} onChange={e => { setRawData(e.target.value); setDataName("Pasted data"); }} /><button type="button" className="text-button" onClick={() => { setRawData(SAMPLE_CSV); setDataName("Synthetic sample"); update("symbol", "DEMO"); }}>Reset sample</button></details>
              {parsed.error && <p className="error">{parsed.error}</p>}
              <p className="fineprint">Up to 2,000 bars. Use raw daily data without corporate actions. Decisions fill at the next supplied open.</p>
              <button className="primary" type="submit" disabled={busy || !!parsed.error}>{busy ? "Running…" : "Run backtest"}<span aria-hidden="true">↗</span></button>
            </form>
          </section>
          <section className="panel recent-panel"><div className="panel-heading"><h2>Recent runs</h2><button className="text-button" onClick={refresh}>Refresh</button></div>
            {jobs.length ? <ul className="run-list">{jobs.map(job => <li key={job.id}><button disabled={busy} onClick={() => openJob(job)} className={job.id === selectedId ? "selected" : ""}><div><strong>{job.symbol}</strong><span>{strategyName(job.strategy)}</span></div><span className={`run-state ${job.status}`}>{job.status}</span></button></li>)}</ul> : <p className="empty-small">Your submitted runs will appear here.</p>}
            <p className="retention">Completed reports and books are saved to the local database.</p>
          </section>
        </aside>
        <div className="results-column">
          {error && <div className="error-banner" role="alert"><strong>Unable to complete request</strong><span>{error}</span><button aria-label="Dismiss error" onClick={() => setError("")}>×</button></div>}
          <div className="results-heading"><div><span className="section-label">RESEARCH RESULTS</span><h2>{report ? `${report.manifest.config.symbol} · ${strategyName(report.manifest.config.strategy)}` : "Your next experiment starts here"}</h2></div>{report && <button className="secondary" onClick={download}>Export JSON <span aria-hidden="true">↓</span></button>}</div>
          <div className={`run-progress ${busy ? "is-running" : ""}`} role="status" aria-live="polite">{busy && <span className="spinner" />}{status || (report ? `${report.manifest.bar_count} observations · ${report.manifest.config.exchange_timezone}` : "Choose a strategy and run the synthetic sample, or import your data.")}</div>
          {report && finalBook ? <>
            <div className="metrics-grid">
              <Metric label="Total return" value={percent(report.metrics.total_return)} detail={`Buy & hold ${percent(report.benchmark_metrics.total_return)}`} positive={report.metrics.total_return >= 0} />
              <Metric label="Sharpe ratio" value={report.metrics.sharpe?.toFixed(2) ?? "—"} detail={report.metrics.sharpe === null ? "Insufficient variation or observations" : `${report.manifest.config.periods_per_year} periods / year`} />
              <Metric label="Max drawdown" value={percent(report.metrics.max_drawdown)} detail={`Buy & hold ${percent(report.benchmark_metrics.max_drawdown)}`} />
              <Metric label="Ending equity" value={money(finalBook.equity)} detail={`${money(report.manifest.config.initial_cash)} starting capital`} />
            </div>
            <EquityChart report={report} />
            <section className="panel"><div className="panel-heading"><div><h2>Portfolio book</h2><p>Final close · {new Date(finalBook.timestamp).toLocaleDateString("en-US", { timeZone: "UTC" })}</p></div><span className="subtle-badge">Simulated</span></div>
              <div className="book-grid"><div><span>Cash</span><strong>{money(finalBook.cash)}</strong></div><div><span>Position</span><strong>{finalBook.quantity} <small>shares</small></strong></div><div><span>Realized P&amp;L</span><strong>{money(finalBook.realized_pnl)}</strong></div><div><span>Unrealized P&amp;L</span><strong>{money(finalBook.unrealized_pnl)}</strong></div></div>
            </section>
            <section className="panel"><div className="panel-heading"><div><h2>Execution ledger</h2><p>{report.fills.length} fills · {money(report.metrics.fees_paid)} commissions</p></div><span className="subtle-badge">Next open</span></div>
              <div className="table-scroll"><table><thead><tr><th>Date (UTC)</th><th>Side</th><th>Shares</th><th>Fill price</th><th>Fee</th></tr></thead><tbody>{report.fills.map((fill, index) => <tr key={index}><td>{new Date(fill.timestamp).toLocaleDateString("en-US", { timeZone: "UTC" })}</td><td><span className={`side ${fill.quantity > 0 ? "buy" : "sell"}`}>{fill.quantity > 0 ? "Buy" : "Sell"}</span></td><td>{Math.abs(fill.quantity)}</td><td>{money(fill.price)}</td><td>{money(fill.fee)}</td></tr>)}</tbody></table>{!report.fills.length && <p className="empty-small">No fills. Check the strategy warm-up, signals, and available capital.</p>}</div>
            </section>
            <details className="panel assumptions"><summary>Research assumptions &amp; reproducibility</summary><ul>{report.manifest.assumptions.map(assumption => <li key={assumption}>{assumption}</li>)}</ul><p>Input SHA-256 <code>{report.manifest.input_sha256}</code></p><p>Short samples demonstrate mechanics, not statistical significance. Export includes inputs and configuration.</p></details>
          </> : <section className="panel empty-results"><h3>From signal to portfolio.</h3><p>See equity, drawdown, holdings and every fill.<br />All results come from the Python research engine.</p><div className="empty-steps"><span>01 Configure</span><i>→</i><span>02 Backtest</span><i>→</i><span>03 Evaluate</span></div></section>}
          <footer className="workspace-footer"><span>QuanTerm / Research workspace</span><span>Historical simulation · No live orders</span></footer>
        </div>
      </div>}
    </main>
  </>;
}
