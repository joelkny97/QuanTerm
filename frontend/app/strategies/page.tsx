import Link from 'next/link';
import { StrategyLibrary } from '../../components/saved-strategies';
import { PageHeading } from '../../components/ui/panel';
import { strategyDocs } from '../../lib/strategies';

export default function Strategies() {
  return <div className="page">
    <PageHeading eyebrow="Strategies" title="Strategy library" description="Built-in strategies and your saved definitions, shared by the backtest lab and paper portfolio." />
    <div className="strategies-layout">
      <StrategyLibrary />
      <div className="strategy-grid">{strategyDocs.map(doc => <article key={doc.id} className="panel strategy-card">
        <span className="section-label">{doc.id.startsWith('pair_') ? 'Pair · portfolio' : 'Single instrument'}</span>
        <h2><Link href={`/strategies/${doc.id}`}>{doc.name}</Link></h2>
        <p>{doc.summary}</p>
      </article>)}</div>
    </div>
  </div>;
}
