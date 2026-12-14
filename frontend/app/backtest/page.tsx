"use client";

import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { SavedStrategyPicker, type SavedStrategy } from "../../components/saved-strategies";
import { ModelStrategyPicker, SdkStrategyPicker, SourceTabs, type StrategySource } from "../../components/strategy-source";
import { EquityChart } from "../../components/equity-chart";
import { SignalAnalysisView } from "../../components/signal-analysis";
import { ExposureTiles } from "../../components/exposure-tiles";
import { ButtonTabs } from "../../components/ui/tabs";
import { ErrorBanner, KpiTile } from "../../components/ui/feedback";
import { JobProgress } from "../../components/ui/job-progress";
import { PageHeading, Panel } from "../../components/ui/panel";
import { strategyDocs } from "../../lib/strategies";
import { DATASET_KEY, type Dataset } from "../../lib/dataset";
import { api, pause } from "../../lib/api";
import { parseMarketData, SAMPLE_CSV } from "../../lib/data";
import { downloadJson } from "../../lib/download";
import { dateUTC, errorMessage, money, percent, tone } from "../../lib/format";
import { PRICE_ADJUSTMENTS, type Fill, type Job, type Report, type ResearchConfig } from "../../lib/types";

/** Buy / Sell, or Sell short / Buy to cover when the fill opens or closes a short. */
const fillSide = (fill: Fill) => fill.quantity > 0
  ? ((fill.position_after ?? 1) <= 0 ? "Buy to cover" : "Buy")
  : ((fill.position_after ?? 0) < 0 ? "Sell short" : "Sell");

const strategyName = (value: string) => strategyDocs.find(item => item.id === value)?.name ?? value;

const initial: ResearchConfig = {
  symbol: "DEMO", strategy: "moving_average", fast: 2, slow: 3, lookback: 20, bollinger_entry: 2, bollinger_exit: 0, rsi_entry: 30, rsi_exit: 70, initial_cash: 10000,
  commission_bps: 5, slippage_bps: 5, max_weight: 1, periods_per_year: 252,
  risk_free_per_period: 0, exchange_timezone: "America/New_York", adjustment: "total_return", allow_short: false, borrow_bps: 0,
};

export default function BacktestPage() {
  const [savedStrategy, setSavedStrategy] = useState<SavedStrategy | null>(null);
  // Read in an effect: after router.push the URL updates once the new page has rendered.
  const [initialStrategy, setInitialStrategy] = useState<string | null>(null);
  const [config, setConfig] = useState(initial);
  const [rawData, setRawData] = useState(SAMPLE_CSV);
  const [dataName, setDataName] = useState("Synthetic sample");
  // A fetched history too long to send inline runs from its saved server-side copy.
  const [savedData, setSavedData] = useState<{ id: string; bars: number; symbol: string } | null>(null);
  // Range used when the Symbol has no loaded data and the lab fetches its history.
  const [fetchStart, setFetchStart] = useState(() => { const day = new Date(); day.setFullYear(day.getFullYear() - 10); return day.toISOString().slice(0, 10); });
  const [fetchEnd, setFetchEnd] = useState(() => new Date().toISOString().slice(0, 10));
  const [jobs, setJobs] = useState<Job[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [reportId, setReportId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [activeJob, setActiveJob] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [arming, setArming] = useState(false);
  const [view, setView] = useState<"overview" | "signals">("overview");
  const [source, setSource] = useState<StrategySource>("builtin");
  const [custom, setCustom] = useState<{ definition: Record<string, unknown>; label: string } | null>(null);
  const [armed, setArmed] = useState("");
  const controller = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const parsed = useMemo(() => {
    if (savedData) return { rows: [], error: "" };
    try { return { rows: parseMarketData(rawData), error: "" }; }
    catch (error) { return { rows: [], error: errorMessage(error, "Invalid data.") }; }
  }, [rawData, savedData]);

  async function refresh() {
    try {
      const result = await api<{ jobs: Job[] }>("v1/jobs");
      setJobs(result.jobs);
    } catch { /* The status bar reports API connectivity. */ }
  }

  useEffect(() => {
    const requestedStrategy = new URLSearchParams(window.location.search).get('strategy');
    setInitialStrategy(requestedStrategy);
    if (requestedStrategy) setSource("saved");
    try {
      const saved = sessionStorage.getItem(DATASET_KEY);
      if (saved) {
        const dataset = JSON.parse(saved);
        if (typeof dataset.dataset_id === "string") {
          setSavedData({ id: dataset.dataset_id, bars: Number(dataset.bar_count), symbol: String(dataset.symbol).toUpperCase() }); setDataName(String(dataset.name));
          setConfig(current => ({ ...current, symbol: String(dataset.symbol), fast: 20, slow: 50 }));
        } else {
          const text = JSON.stringify(dataset.rows);
          const rows = parseMarketData(text);
          setRawData(text); setDataName(String(dataset.name));
          setConfig(current => ({ ...current, symbol: String(rows[0].symbol ?? dataset.symbol), fast: 20, slow: 50 }));
        }
        sessionStorage.removeItem(DATASET_KEY);
      } else {
        const symbol = new URLSearchParams(window.location.search).get("symbol");
        if (symbol) setConfig(current => ({ ...current, symbol: symbol.toUpperCase().slice(0, 20) }));
      }
    } catch { setError("Unable to load the fetched dataset. Return to the data page and fetch again."); }
    let active = true;
    api<{ jobs: Job[] }>("v1/jobs").then(result => { if (active) setJobs(result.jobs); }).catch(() => {});
    return () => { active = false; controller.current?.abort(); };
  }, []);

  function update<K extends keyof ResearchConfig>(key: K, value: ResearchConfig[K]) {
    setConfig(current => ({ ...current, [key]: value }));
  }

  async function watchJob(jobId: string, signal: AbortSignal) {
    setSelectedId(jobId);
    for (let attempts = 0; attempts < 240; attempts++) {
      const job = await api<Job>(`v1/jobs/${jobId}`, { signal });
      setActiveJob(job.status === "queued" || job.status === "running" ? jobId : null);
      setStatus(job.status === "queued" ? "Queued for a worker…" : `Running backtest${job.stage && job.stage !== "running" ? ` · ${job.stage}` : ""}…`);
      if (job.status === "failed") throw new Error(job.error || "The backtest failed.");
      if (job.status === "cancelled") throw new Error("The run was cancelled.");
      if (job.status === "succeeded") {
        const result = await api<Report>(`v1/runs/${jobId}`, { signal });
        setReport(result); setReportId(jobId); setStatus("Run complete");
        return;
      }
      await pause(750, signal);
    }
    throw new Error("This run is still active. Open it in Recent runs to check again.");
  }

  // The symbol the loaded data belongs to (null when rows carry no symbol column).
  const dataSymbol = savedData?.symbol ?? (typeof parsed.rows[0]?.symbol === "string" ? parsed.rows[0].symbol.toUpperCase() : null);
  const needsFetch = !!dataSymbol && !!config.symbol && dataSymbol !== config.symbol.toUpperCase();

  async function fetchHistory(signal: AbortSignal) {
    setStatus(`Fetching ${config.symbol} daily history…`);
    const fetched = await api<Dataset>("v1/data/history", { method: "POST", signal, body: JSON.stringify({ symbol: config.symbol, start: fetchStart, end: fetchEnd, interval: "1d", source: "yahoo_daily" }) });
    if (!fetched.id || !fetched.backtest_ready) throw new Error(fetched.validation_error || `No usable daily history for ${config.symbol}.`);
    const loaded = { id: fetched.id, bars: fetched.bar_count, symbol: fetched.symbol.toUpperCase() };
    setSavedData(loaded); setDataName(`${fetched.provider} · ${fetched.symbol} · ${fetched.start}–${fetched.end}`);
    return loaded;
  }

  async function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (parsed.error && !needsFetch) { setError(parsed.error); return; }
    if (source === "builtin" && config.fast >= config.slow) { setError("The fast window must be smaller than the slow window."); return; }
    if ((source === "sdk" || source === "model") && !custom) { setError("Choose a strategy module or model first."); return; }
    if (source === "saved" && !savedStrategy) { setError("Choose a saved strategy first."); return; }
    controller.current?.abort();
    const abort = new AbortController(); controller.current = abort;
    setBusy(true); setError(""); setStatus("Submitting backtest…");
    try {
      const data = needsFetch ? await fetchHistory(abort.signal) : savedData;
      setStatus("Submitting backtest…");
      const job = await api<Job>("v1/backtests/jobs", { method: "POST", signal: abort.signal, body: JSON.stringify({ ...(data ? { dataset_id: data.id } : { rows: parsed.rows }), config: { ...config, ...(source === "saved" && savedStrategy ? { strategy_id: savedStrategy.id } : (source === "sdk" || source === "model") && custom ? { strategy_definition: custom.definition } : {}) } }) });
      await refresh();
      await watchJob(job.id, abort.signal);
    } catch (error) {
      if (!abort.signal.aborted) { setError(errorMessage(error, "Unable to run backtest.")); setStatus(""); }
    } finally { setActiveJob(null); if (!abort.signal.aborted) { setBusy(false); await refresh(); } }
  }

  async function armLive() {
    if (!report) return;
    const settings = report.manifest.config;
    setArming(true); setError(""); setArmed("");
    try {
      const armedStrategy = await api<{ id: string; name: string; latest: { action: string } | null }>("v1/signals/armed", { method: "POST", body: JSON.stringify({
        symbol: settings.symbol, name: `${settings.symbol} · ${strategyName(settings.strategy)}`,
        strategy_definition: report.manifest.strategy_definition,
        adjustment: report.manifest.adjustment ?? "total_return", allow_short: Boolean(settings.allow_short), max_weight: settings.max_weight,
        exchange_timezone: settings.exchange_timezone,
      }) });
      setArmed(`${armedStrategy.name} armed · latest: ${armedStrategy.latest?.action ?? "no signal yet"}`);
    } catch (failure) { setError(errorMessage(failure, "Unable to arm this strategy.")); }
    finally { setArming(false); }
  }

  async function openJob(job: Job) {
    controller.current?.abort(); const abort = new AbortController(); controller.current = abort;
    setBusy(true); setError("");
    try { await watchJob(job.id, abort.signal); }
    catch (error) { if (!abort.signal.aborted) { setError(errorMessage(error, "Unable to open run.")); setStatus(""); } }
    finally { setActiveJob(null); if (!abort.signal.aborted) { setBusy(false); await refresh(); } }
  }

  async function cancelRun() {
    if (!activeJob) return;
    try { await api(`v1/jobs/${activeJob}/cancel`, { method: "POST", body: "{}" }); }
    catch (error) { setError(errorMessage(error, "Unable to cancel the run.")); }
  }

  async function importFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    try {
      if (file.size > 900_000) throw new Error("Use a data file under 900 KB.");
      const text = await file.text(); const rows = parseMarketData(text);
      setRawData(text); setDataName(file.name); setSavedData(null); setError("");
      if (typeof rows[0].symbol === "string") update("symbol", rows[0].symbol.toUpperCase());
    } catch (error) { setError(errorMessage(error, "Unable to import this file.")); }
    event.target.value = "";
  }

  const finalBook = report?.snapshots.at(-1);
  return <div className="page">
    <PageHeading eyebrow="Strategy research" title="Backtest lab" description="Test an idea. Understand the trades behind the result."><div className="export-controls"><Link className="secondary" href="/backtest/portfolio">Portfolio backtest →</Link><span className="scope-tag">USD · {config.allow_short ? "Long / short" : "Long-only"} · Daily bars</span></div></PageHeading>
    <div className="research-layout">
      <aside>
        <Panel className="config-panel" title="Configure a backtest">
          <form className="form-body" onSubmit={run}>
            <SourceTabs value={source} disabled={busy} onChange={value => { setSource(value); setCustom(null); if (value !== "saved") setSavedStrategy(null); }} />
            {source === "saved" && <><SavedStrategyPicker value={savedStrategy?.id || ''} onChange={setSavedStrategy} mode="single" disabled={busy} initialId={initialStrategy} /><Link href="/strategies">Create or manage saved strategies →</Link></>}
            {source === "sdk" && <SdkStrategyPicker onDefinition={(definition, label) => setCustom(definition ? { definition, label } : null)} />}
            {source === "model" && <ModelStrategyPicker onDefinition={(definition, label) => setCustom(definition ? { definition, label } : null)} />}
            {source === "builtin" && <label>Strategy<select value={config.strategy} onChange={e => update("strategy", e.target.value as ResearchConfig["strategy"])}>{strategyDocs.filter(s => !s.id.startsWith('pair_')).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
            <div className="field-pair"><label>Symbol<input value={config.symbol} required maxLength={20} onChange={e => update("symbol", e.target.value.toUpperCase())} /></label><label>Initial capital <span>USD</span><input type="number" min="1" step="any" required value={config.initial_cash} onChange={e => update("initial_cash", Number(e.target.value))} /></label></div>
            {source === "builtin" && <><Link href={`/strategies/${config.strategy}`}>How this strategy works →</Link>
              {['donchian', 'bollinger', 'rsi'].includes(config.strategy) && <label>Lookback (bars)<input type="number" min="2" max="2000" value={config.lookback} onChange={e => update('lookback', Number(e.target.value))} /></label>}
              {config.strategy === 'bollinger' && <div className="field-pair"><label>Entry z-score<input type="number" step="0.1" value={config.bollinger_entry} onChange={e => update('bollinger_entry', Number(e.target.value))} /></label><label>Exit z-score<input type="number" step="0.1" value={config.bollinger_exit} onChange={e => update('bollinger_exit', Number(e.target.value))} /></label></div>}
              {config.strategy === 'rsi' && <div className="field-pair"><label>RSI entry<input type="number" value={config.rsi_entry} onChange={e => update('rsi_entry', Number(e.target.value))} /></label><label>RSI exit<input type="number" value={config.rsi_exit} onChange={e => update('rsi_exit', Number(e.target.value))} /></label></div>}
              <div className="field-pair"><label>Fast window <span>bars</span><input type="number" min="1" max="1999" required disabled={config.strategy === "buy_and_hold"} value={config.fast} onChange={e => update("fast", Number(e.target.value))} /></label><label>Slow window <span>bars</span><input type="number" min="2" max="2000" required disabled={config.strategy === "buy_and_hold"} value={config.slow} onChange={e => update("slow", Number(e.target.value))} /></label></div>
            </>}
            <div className="form-divider" />
            <div className="section-label">Execution &amp; risk</div>
            <div className="field-pair"><label>Commission <span>bps</span><input type="number" min="0" max="9999" step="0.1" required value={config.commission_bps} onChange={e => update("commission_bps", Number(e.target.value))} /></label><label>Slippage <span>bps</span><input type="number" min="0" max="9999" step="0.1" required value={config.slippage_bps} onChange={e => update("slippage_bps", Number(e.target.value))} /></label></div>
            <label>Prices<select value={config.adjustment} onChange={e => update("adjustment", e.target.value as ResearchConfig["adjustment"])}>{PRICE_ADJUSTMENTS.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
            <p className="fineprint">{PRICE_ADJUSTMENTS.find(item => item.id === config.adjustment)?.detail}</p>
            <label className="check"><input type="checkbox" checked={config.allow_short} onChange={e => update("allow_short", e.target.checked)} /> Allow short selling</label>
            {config.allow_short && <label>Borrow cost <span>bps / year</span><input type="number" min="0" max="10000" step="1" value={config.borrow_bps} onChange={e => update("borrow_bps", Number(e.target.value))} /></label>}
            <label>Maximum allocation <span>% {config.allow_short ? "long or short" : ""}</span><input type="number" min="0" max="100" step="0.1" required value={Number((config.max_weight * 100).toFixed(6))} onChange={e => update("max_weight", Number(e.target.value) / 100)} /></label>
            <details className="data-details"><summary>Advanced research settings</summary><div className="advanced-fields"><label>Periods per year<input type="number" min="1" required value={config.periods_per_year} onChange={e => update("periods_per_year", Number(e.target.value))} /></label><label>Risk-free return per period <span>decimal</span><input type="number" min="-0.999" step="any" value={config.risk_free_per_period} onChange={e => update("risk_free_per_period", Number(e.target.value))} /></label><label>Exchange timezone<input required value={config.exchange_timezone} onChange={e => update("exchange_timezone", e.target.value)} /></label></div></details>
            <div className="form-divider" /><div className="section-label">Market data</div>
            <div className="data-source"><span className="file-symbol" aria-hidden="true">▤</span><div><strong title={dataName}>{dataName}</strong><small>{savedData ? `${savedData.bars} daily bars · saved dataset` : `${parsed.rows.length} daily bars · CSV / JSON`}</small></div><button type="button" className="text-button" onClick={() => fileInput.current?.click()}>Import</button></div>
            <input ref={fileInput} type="file" accept=".csv,.json,text/csv,application/json" aria-label="Import market data" className="visually-hidden" onChange={importFile} />
            <details className="data-details"><summary>View or paste data</summary><label className="visually-hidden" htmlFor="market-data">Market data CSV or JSON</label><textarea id="market-data" value={rawData} spellCheck={false} onChange={e => { setRawData(e.target.value); setDataName("Pasted data"); setSavedData(null); }} /><button type="button" className="text-button" onClick={() => { setRawData(SAMPLE_CSV); setDataName("Synthetic sample"); setSavedData(null); update("symbol", "DEMO"); }}>Reset sample</button></details>
            {needsFetch && <><p className="fineprint" role="note">The loaded data is {dataSymbol}. Running fetches {config.symbol} daily history for this range and backtests it.</p>
              <div className="field-pair"><label>History from<input type="date" required value={fetchStart} max={fetchEnd} onChange={e => setFetchStart(e.target.value)} /></label><label>To<input type="date" required value={fetchEnd} min={fetchStart} onChange={e => setFetchEnd(e.target.value)} /></label></div></>}
            {parsed.error && !needsFetch && <p className="error">{parsed.error}</p>}
            <p className="fineprint">Paste or import up to 2,000 bars, or send a fetched history of any length. Splits and dividends follow the Prices setting. Decisions fill at the next supplied open. <Link href="/data/historical">Fetch market history →</Link></p>
            <button className="primary" type="submit" disabled={busy || (!!parsed.error && !needsFetch)}>{busy ? "Running…" : needsFetch ? `Fetch ${config.symbol} & run backtest` : "Run backtest"}<span aria-hidden="true">↗</span></button>
          </form>
        </Panel>
        <Panel title="Recent runs" actions={<button className="text-button" onClick={refresh}>Refresh</button>}>
          {jobs.length ? <ul className="run-list">{jobs.map(job => <li key={job.id}><button disabled={busy} onClick={() => openJob(job)} className={job.id === selectedId ? "selected" : ""}><div><strong>{job.symbol}</strong><span>{strategyName(job.strategy)}</span></div><JobProgress job={job} /></button></li>)}</ul> : <p className="empty-small">Your submitted runs will appear here.</p>}
          <p className="retention">Completed reports and books are saved to the <Link className="text-link" href="/library">library</Link>.</p>
        </Panel>
      </aside>
      <div className="results-column">
        {error && <ErrorBanner title="Unable to complete request" onDismiss={() => setError("")}>{error}</ErrorBanner>}
        {armed && <p className="fineprint" role="status">{armed}. <Link href="/signals">View live signals →</Link></p>}
        <div className="results-heading"><div><span className="section-label">Research results</span><h2>{report ? `${report.manifest.config.symbol} · ${strategyName(report.manifest.config.strategy)}` : "Your next experiment starts here"}</h2></div>{activeJob && <button className="secondary" onClick={() => void cancelRun()}>Cancel run</button>}{report && !activeJob && <button className="secondary" disabled={arming} onClick={() => void armLive()}>{arming ? "Arming…" : "Arm live"}</button>}{report && reportId && !activeJob && <Link className="secondary" href={`/assistant?ref=run:${reportId}`}>Analyze with assistant</Link>}{report && !activeJob && <button className="secondary" onClick={() => downloadJson(`quanterm-${report.manifest.config.symbol}-${reportId || "run"}.json`, report)}>Export JSON <span aria-hidden="true">↓</span></button>}</div>
        <div className={`run-progress ${busy ? "is-running" : ""}`} role="status" aria-live="polite">{busy && <span className="spinner" />}{status || (report ? `${report.manifest.bar_count} observations · ${report.manifest.config.exchange_timezone}${report.manifest.adjustment ? ` · ${PRICE_ADJUSTMENTS.find(item => item.id === report.manifest.adjustment)?.label} prices` : ""}` : "Choose a strategy and run the synthetic sample, or import your data.")}</div>
        {report && finalBook && <ButtonTabs label="Result views" items={[["overview", "Overview"], ["signals", "Signals"]] as const} active={view} onSelect={setView} />}
        {report && finalBook && view === "signals" ? <SignalAnalysisView analysis={report.signal_analysis} /> : report && finalBook ? <>
          <div className="metrics-grid">
            <KpiTile label="Total return" value={percent(report.metrics.total_return)} detail={`Buy & hold ${percent(report.benchmark_metrics.total_return)}`} tone={tone(report.metrics.total_return) || 'positive'} />
            <KpiTile label="Sharpe ratio" value={report.metrics.sharpe?.toFixed(2) ?? "—"} detail={report.metrics.sharpe === null ? "Insufficient variation or observations" : `${report.manifest.config.periods_per_year} periods / year`} />
            <KpiTile label="Max drawdown" value={percent(report.metrics.max_drawdown)} detail={`Buy & hold ${percent(report.benchmark_metrics.max_drawdown)}`} />
            <KpiTile label="Ending equity" value={money(finalBook.equity)} detail={report.metrics.dividends_received ? `${money(report.metrics.dividends_received)} dividends received` : `${money(report.manifest.config.initial_cash)} starting capital`} />
          </div>
          <ExposureTiles exposure={report.exposure} />
          <EquityChart report={report} />
          <Panel title="Portfolio book" subtitle={`Final close · ${dateUTC(finalBook.timestamp)}`} actions={<span className="subtle-badge">Simulated</span>}>
            <div className="book-grid"><div><span>Cash</span><strong>{money(finalBook.cash)}</strong></div><div><span>Position</span><strong>{finalBook.quantity} <small>shares</small></strong></div><div><span>Realized P&amp;L</span><strong className={tone(finalBook.realized_pnl)}>{money(finalBook.realized_pnl)}</strong></div><div><span>Unrealized P&amp;L</span><strong className={tone(finalBook.unrealized_pnl)}>{money(finalBook.unrealized_pnl)}</strong></div>{report.manifest.adjustment === "raw" && <div><span>Dividends</span><strong>{money(finalBook.dividends ?? 0)}</strong></div>}</div>
          </Panel>
          <Panel title="Execution ledger" subtitle={`${report.fills.length} fills · ${money(report.metrics.fees_paid)} commissions`} actions={<span className="subtle-badge">Next open</span>}>
            <div className="table-scroll"><table><thead><tr><th>Date (UTC)</th><th>Side</th><th>Shares</th><th>Fill price</th><th>Fee</th></tr></thead><tbody>{report.fills.map((fill, index) => <tr key={index}><td>{dateUTC(fill.timestamp)}</td><td><span className={`side ${fill.quantity > 0 ? "buy" : "sell"}`}>{fillSide(fill)}</span></td><td>{Math.abs(fill.quantity)}</td><td>{money(fill.price)}</td><td>{money(fill.fee)}</td></tr>)}</tbody></table>{!report.fills.length && <p className="empty-small">No fills. Check the strategy warm-up, signals, and available capital.</p>}</div>
          </Panel>
          <details className="panel assumptions"><summary>Research assumptions &amp; reproducibility</summary><ul>{report.manifest.assumptions.map(assumption => <li key={assumption}>{assumption}</li>)}</ul><p>Input SHA-256 <code>{report.manifest.input_sha256}</code></p><p>Short samples demonstrate mechanics, not statistical significance. Export includes inputs and configuration.</p></details>
        </> : <section className="panel empty-results"><h3>From signal to portfolio.</h3><p>See equity, drawdown, holdings and every fill. All results come from the Python research engine.</p><div className="empty-steps"><span>01 Configure</span><i>→</i><span>02 Backtest</span><i>→</i><span>03 Evaluate</span></div></section>}
      </div>
    </div>
  </div>;
}
