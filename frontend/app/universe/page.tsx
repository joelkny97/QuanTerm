import { Suspense } from 'react';
import { PageHeading } from '../../components/ui/panel';
import { UniversePage } from '../../components/universe/universe-page';

export default function Universe() {
  return <div className="page">
    <PageHeading eyebrow="Universe" title="Universe" description="Companies, people, asset managers, funds and instruments under one id, with every relationship between them: listings, insiders, holders, industries, price pairs, news and events." />
    <Suspense><UniversePage /></Suspense>
  </div>;
}
