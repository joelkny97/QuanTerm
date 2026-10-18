"use client";

import { FormEvent, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { compact, type DailyFundamentals, type Statements } from '../lib/company';
import { errorMessage, percent } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { HighchartsChart } from './highcharts-chart';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';

const STATEMENTS = [['income', 'Income statement'], ['per_share', 'Per share'], ['cash_flow', 'Cash flow'], ['balance', 'Balance sheet'], ['shares', 'Shares']] as const;
const CHARTED = [['pe_ttm', 'P/E (TTM)', 'number'], ['ps_ttm', 'P/S (TTM)', 'number'], ['pb', 'P/B', 'number'], ['earnings_yield', 'Earnings yield', 'return'],
  ['fcf_yield', 'FCF yield', 'return'], ['revenue_growth_yoy', 'Revenue growth (YoY)', 'return'], ['net_margin', 'Net margin', 'return'], ['roe', 'Return on equity', 'return']] as const;

export function FundamentalsPage() {
  const [symbol, setSymbol] = useState('AAPL');
  const [period, setPeriod] = useState<'Q' | 'FY'>('Q');
  const [source, setSource] = useState('auto');
  const [table, setTable] = useState<Statements | null>(null);
  const [daily, setDaily] = useState<DailyFundamentals | null>(null);
  const [ratio, setRatio] = useState<string>('pe_ttm');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [dailyError, setDailyError] = useState('');

  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get('symbol');
    if (requested) setSymbol(requested.toUpperCase().slice(0, 20));
  }, []);

  async function load(event?: FormEvent) {
    event?.preventDefault();
    setBusy(true); setError(''); setDailyError(''); setDaily(null);
    try {
      const result = await api<Statements>(`v1/fundamentals/${encodeURIComponent(symbol)}?period=${period}&limit=12&source=${source}`);
      setTable(result);
      api<DailyFundamentals>(`v1/fundamentals/${encodeURIComponent(symbol)}/daily?source=${source}`)
        .then(setDaily).catch(failure => setDailyError(errorMessage(failure, 'Valuation history is unavailable.')));
    } catch (failure) {
      setTable(null); setError(errorMessage(failure, 'Unable to load fundamentals.'));
    } finally { setBusy(false); }
  }

  const latest = (key: string) => {
    const values = daily?.series[key] ?? [];
    for (let index = values.length - 1; index >= 0; index--) if (values[index] !== null) return values[index];
    return null;
  };
  const charted = CHARTED.find(item => item[0] === ratio) ?? CHARTED[0];
  const units = Object.fromEntries((table?.catalog ?? []).map(item => [item.key, item]));

  return <div className="data-layout">
    <Panel className="data-config" title="Company fundamentals" subtitle="Reported financials and point-in-time valuation">
      <form className="form-body" onSubmit={load}>
        <label>Symbol<input value={symbol} pattern={SYMBOL_PATTERN} maxLength={22} required disabled={busy} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>
        <div className="field-pair">
          <label>Periods<select value={period} disabled={busy} onChange={e => setPeriod(e.target.value as 'Q' | 'FY')}><option value="Q">Quarterly</option><option value="FY">Annual</option></select></label>
          <label>Source<select value={source} disabled={busy} onChange={e => setSource(e.target.value)}><option value="auto">Automatic</option><option value="sec">SEC EDGAR</option><option value="yahoo">Yahoo</option></select></label>
        </div>
        <p className="fineprint">US filers come from SEC EDGAR XBRL with exact filing dates; other companies fall back to Yahoo with estimated dates. Research and backtests only see a value from the day after it was filed.</p>
        <button className="primary" type="submit" disabled={busy}>{busy ? 'Loading…' : 'Load fundamentals'}<span aria-hidden="true">↗</span></button>
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Fundamentals request failed">{error}</ErrorBanner>}
      {table ? <>
        <div className="results-heading"><div><span className="section-label">{table.source === 'sec' ? `SEC EDGAR · CIK ${table.cik}` : 'Yahoo fundamentals'} · {table.currency}</span><h2>{table.symbol} · {table.name}</h2></div></div>
        {daily && <>
          {daily.currency_mismatch && <p className="fineprint">Financials and the listing trade in different currencies, so valuation ratios are not computed.</p>}
          <div className="metrics-grid">
            <KpiTile label="Market cap" value={compact(latest('market_cap'))} detail="Price × shares outstanding" />
            <KpiTile label="P/E (TTM)" value={latest('pe_ttm')?.toFixed(1) ?? '—'} detail={`Earnings yield ${percent(latest('earnings_yield'))}`} />
            <KpiTile label="P/S (TTM)" value={latest('ps_ttm')?.toFixed(2) ?? '—'} detail={`P/B ${latest('pb')?.toFixed(2) ?? '—'}`} />
            <KpiTile label="Revenue growth" value={percent(latest('revenue_growth_yoy'))} detail={`Net margin ${percent(latest('net_margin'))}`} />
          </div>
          <Panel title="Valuation history" subtitle="Point in time: each day uses only filings published before it" actions={<select aria-label="Valuation series" value={ratio} onChange={e => setRatio(e.target.value)}>{CHARTED.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>}>
            <HighchartsChart title={`${table.symbol} ${charted[1]}`} labels={daily.dates} unit={charted[2]} series={[{ label: charted[1], values: daily.series[charted[0]] ?? [], color: 'series1' }]} />
          </Panel>
        </>}
        {dailyError && <p className="error" role="alert">{dailyError}</p>}
        {STATEMENTS.map(([statement, title]) => {
          const keys = Object.keys(table.metrics).filter(key => units[key]?.statement === statement);
          if (!keys.length) return null;
          return <Panel key={statement} title={title} subtitle={period === 'Q' ? 'Quarterly · latest reported values' : 'Annual · latest reported values'}>
            <div className="table-scroll"><table className="statement-table"><thead><tr><th>{table.currency}</th>{table.labels.map((label, index) => <th key={table.ends[index]} title={`Period ending ${table.ends[index]}`}>{label}</th>)}</tr></thead>
              <tbody>{keys.map(key => <tr key={key}><td>{units[key]?.label ?? key}</td>{table.metrics[key].map((value, index) => <td key={index}>{compact(value, units[key]?.unit)}{table.derived[key]?.[index] && <sup title="Derived: fiscal year minus nine-month year-to-date">*</sup>}</td>)}</tr>)}</tbody>
              {statement === 'income' && <tfoot><tr><td>First filed</td>{table.filed.map((filed, index) => <td key={index}>{filed ?? '—'}</td>)}</tr></tfoot>}
            </table></div>
          </Panel>;
        })}
        <details className="panel assumptions"><summary>Source &amp; point-in-time rules</summary><ul>{table.notes.map(note => <li key={note}>{note}</li>)}<li>Per-share values and share counts are rescaled for splits after their filing date, so ratios use as-traded prices consistently.</li></ul></details>
      </> : !error && <EmptyState title="Financials you can trust in a backtest.">Load reported revenue, earnings, cash flow and balance-sheet data, plus valuation ratios computed only from what was public on each day.</EmptyState>}
    </div>
  </div>;
}
