import { Suspense } from 'react';
import { ResearchLab } from '../../components/research/research-lab';
import { PageHeading } from '../../components/ui/panel';

export default function ResearchPage() {
  return <div className="page">
    <PageHeading eyebrow="Quant research" title="Research lab" description="Build signals from blocks, test statistical structure, then send a strategy to the backtest lab."><span className="scope-tag">Daily bars · research view</span></PageHeading>
    <Suspense fallback={<p className="fineprint">Loading research tools…</p>}><ResearchLab /></Suspense>
  </div>;
}
