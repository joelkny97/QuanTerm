"use client";

import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage, money, percent } from '../lib/format';
import { instrumentLabel, totalGreeks, type Summary } from '../lib/portfolio';
import { ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';

/** Dollar greeks for one paper book (computed by the Python summary). */
export function PortfolioGreeks({ bookId }: { bookId: string }) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { api<Summary>('v1/portfolio/summary').then(setSummary).catch(failure => setError(errorMessage(failure, 'Unable to load greeks.'))); }, [bookId]);
  if (error) return <ErrorBanner title="Greeks unavailable">{error}</ErrorBanner>;
  if (!summary) return <p className="empty-small">Loading greeks…</p>;
  const positions = summary.positions.filter(position => position.book_id === bookId);
  const { totals, byUnderlying } = totalGreeks(positions);
  return <>
    <div className="metrics-grid">
      <KpiTile label="Dollar delta" value={money(totals.dollar_delta)} detail="Stock-equivalent exposure" tone={totals.dollar_delta < 0 ? 'negative' : ''} />
      <KpiTile label="Gamma" value={money(totals.gamma_1pct)} detail="Delta change per 1% move" />
      <KpiTile label="Vega" value={money(totals.vega)} detail="Per implied-vol point" />
      <KpiTile label="Theta" value={money(totals.theta)} detail="Per calendar day" tone={totals.theta < 0 ? 'negative' : totals.theta > 0 ? 'positive' : ''} />
    </div>
    <Panel title="By underlying" subtitle="Stocks and the options written on them, netted">
      <div className="table-scroll"><table><thead><tr><th>Underlying</th><th>Dollar delta</th><th>Gamma / 1%</th><th>Vega</th><th>Theta / day</th></tr></thead>
        <tbody>{byUnderlying.map(row => <tr key={row.underlying}><td>{row.underlying}</td><td>{money(row.dollar_delta)}</td><td>{money(row.gamma_1pct)}</td><td>{money(row.vega)}</td><td>{money(row.theta)}</td></tr>)}</tbody></table>
        {!byUnderlying.length && <p className="empty-small">No open positions.</p>}</div>
    </Panel>
    <Panel title="Positions" subtitle="Options use the volatility implied by their mark">
      <div className="table-scroll"><table><thead><tr><th>Instrument</th><th>Qty</th><th>IV</th><th>Delta</th><th>Gamma / 1%</th><th>Vega</th><th>Theta / day</th><th>Status</th></tr></thead>
        <tbody>{positions.map(position => <tr key={position.id}><td className="text">{instrumentLabel(position)}</td><td>{position.quantity}</td>
          <td>{position.greeks?.iv ? percent(position.greeks.iv, 1) : '—'}</td><td>{money(position.greeks?.dollar_delta ?? 0)}</td><td>{money(position.greeks?.gamma_1pct ?? 0)}</td>
          <td>{money(position.greeks?.vega ?? 0)}</td><td>{money(position.greeks?.theta ?? 0)}</td><td className="muted">{position.greeks?.status ?? '—'}</td></tr>)}</tbody></table></div>
      <p className="retention">Black–Scholes with a 4% rate; an option needs a mark and a quote for its underlying (from a stock in any book or the market stream).</p>
    </Panel>
  </>;
}
