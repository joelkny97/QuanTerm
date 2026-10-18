import type { CorporateActionSummary, DataQuality } from '../lib/types';
import { Panel } from './ui/panel';

const BASIS: Record<string, string> = { split_adjusted: 'Split-adjusted closes', raw: 'As-traded closes' };

/** Data-quality checks and corporate actions for a fetched dataset (computed by the Python data engine). */
export function DataQualityPanel({ quality, actions }: { quality?: DataQuality; actions?: CorporateActionSummary }) {
  if (!quality) return null;
  const recon = quality.stats.reconciliation;
  const recent = (actions?.actions ?? []).slice(-12).reverse();
  return <Panel title="Data quality & corporate actions" subtitle={`${quality.stats.first ?? '—'} → ${quality.stats.last ?? '—'}`}
    actions={<span className={`subtle-badge ${quality.passed ? 'positive' : 'negative'}`}>{quality.passed ? 'Checks passed' : 'Needs review'}</span>}>
    <div className="book-grid">
      <div><span>Provider basis</span><strong>{BASIS[quality.stats.basis ?? ''] ?? '—'}</strong></div>
      <div><span>Splits</span><strong>{quality.stats.splits ?? 0}</strong></div>
      <div><span>Dividends</span><strong>{actions?.dividends ?? quality.stats.dividends ?? 0}{actions?.dividends_inferred && <small> inferred</small>}</strong></div>
      <div><span>Adjusted-close check</span><strong>{recon?.max_error == null ? '—' : recon.max_error < 0.005 ? 'Matches' : `Off by ${(recon.max_error * 100).toFixed(2)}%`}</strong></div>
    </div>
    {quality.issues.length > 0 && <ul className="quality-issues">{quality.issues.map(issue => <li key={issue.code} className={issue.severity}>
      <strong>{issue.severity === 'error' ? 'Error' : 'Warning'}</strong> {issue.message} <span>({issue.count}{issue.sessions.length ? ` · e.g. ${issue.sessions.join(', ')}` : ''})</span>
    </li>)}</ul>}
    {recent.length > 0 && <div className="table-scroll"><table><thead><tr><th>Ex-date</th><th>Action</th><th>Amount</th></tr></thead><tbody>{recent.map(action => <tr key={action.session}>
      <td>{action.session}</td>
      <td>{[action.split_ratio ? 'Split' : '', action.dividend ? `Dividend${action.dividend_source === 'inferred' ? ' (inferred)' : ''}` : ''].filter(Boolean).join(' + ')}</td>
      <td>{[action.split_ratio ? `${action.split_ratio}:1` : '', action.dividend ? action.dividend.toFixed(4) : ''].filter(Boolean).join(' · ')}</td>
    </tr>)}</tbody></table></div>}
    <p className="retention">Prices are kept as the provider sent them. Backtests and exports choose total-return, split-adjusted or as-traded prices.{(actions?.actions.length ?? 0) > recent.length ? ` Showing the latest ${recent.length} of ${actions?.actions.length} actions.` : ''}</p>
  </Panel>;
}
