import Link from 'next/link';
import { notFound } from 'next/navigation';
import { WorkspaceHeader } from '../../../components/workspace-header';
import { strategyDocs } from '../../../lib/strategies';
export function generateStaticParams() { return strategyDocs.map(item => ({strategy: item.id})); }
export default async function StrategyDocumentation({params}: {params: Promise<{strategy: string}>}) {
  const {strategy} = await params;
  const doc = strategyDocs.find(item => item.id === strategy);
  if (!doc) notFound();
  return <><WorkspaceHeader /><main><article className="panel strategy-doc"><Link href="/strategies">← All strategies</Link><h1>{doc.name}</h1><p>{doc.summary}</p><h2>Signals</h2><p>{doc.signals}</p><h2>Parameters</h2><p>{doc.parameters}</p><h2>Limitations</h2><p>{doc.limitations}</p><h2>Execution and saved books</h2><p>Signals use completed bars and fill no earlier than the next supplied open. Simulations are single-stock, long-only, integer-share portfolios with configurable fees, slippage and a weight cap. Completed API runs save a portfolio book and simulated execution book in Books &amp; reports. Raw-price corporate actions are not modeled.</p><Link href="/">Open Strategy lab →</Link></article></main></>;
}
