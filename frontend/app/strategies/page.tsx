import { StrategyLibrary } from '../../components/saved-strategies';
import Link from 'next/link';
import { WorkspaceHeader } from '../../components/workspace-header';
import { strategyDocs } from '../../lib/strategies';
export default function Strategies() {
  return <><WorkspaceHeader /><main><h1>Strategy guide</h1><StrategyLibrary /><div className="results-column">{strategyDocs.map(doc => <article key={doc.id} className="panel strategy-doc"><h2><Link href={`/strategies/${doc.id}`}>{doc.name}</Link></h2><p>{doc.summary}</p></article>)}</div></main></>;
}
