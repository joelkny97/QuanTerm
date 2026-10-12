import { RouteTabs } from '../../components/route-tabs';
import { PageHeading } from '../../components/ui/panel';

const TABS = [
  { href: '/library', label: 'Books & reports' },
  { href: '/library/objects', label: 'Manage objects' },
] as const;

export default function LibraryLayout({ children }: { children: React.ReactNode }) {
  return <div className="page">
    <PageHeading eyebrow="Library" title="Research library" description="Saved datasets, reports and simulated books survive API restarts." />
    <RouteTabs items={TABS} label="Library views" />
    {children}
  </div>;
}
