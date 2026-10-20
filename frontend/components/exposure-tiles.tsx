import { money, percent } from '../lib/format';
import type { ExposureProfile } from '../lib/types';
import { KpiTile } from './ui/feedback';

/** Exposure KPIs shared by backtest and portfolio results. */
export function ExposureTiles({ exposure }: { exposure?: ExposureProfile }) {
  if (!exposure) return null;
  return <div className="metrics-grid" aria-label="Exposure">
    <KpiTile label="Dollar delta now" value={money(exposure.dollar_delta)} detail={exposure.beta_adjusted_delta !== null ? `Beta-adjusted ${money(exposure.beta_adjusted_delta)}` : 'Beta unavailable'} />
    <KpiTile label={`Beta to ${exposure.reference}`} value={exposure.beta?.toFixed(2) ?? '—'} detail="From daily returns" />
    <KpiTile label="Average net exposure" value={percent(exposure.average_net, 0)} detail={`Gross ${percent(exposure.average_gross, 0)} · max ${percent(exposure.max_gross, 0)}`} />
    <KpiTile label="Time in market" value={percent((exposure.time_long ?? 0) + (exposure.time_short ?? 0), 0)} detail={`Long ${percent(exposure.time_long, 0)} · short ${percent(exposure.time_short, 0)}`} />
  </div>;
}
