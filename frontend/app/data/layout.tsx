import { RouteTabs } from '../../components/route-tabs';
import { PageHeading } from '../../components/ui/panel';

const TABS = [
  { href: '/data/historical', label: 'Historical' },
  { href: '/data/live', label: 'Live daily' },
  { href: '/data/stream', label: 'Tick stream' },
  { href: '/data/options', label: 'Options' },
] as const;

export default function DataLayout({ children }: { children: React.ReactNode }) {
  return <div className="page">
    <PageHeading eyebrow="Data desk" title="Market data" description="Fetch history, watch the live session, stream ticks and inspect option chains." />
    <RouteTabs items={TABS} label="Data views" />
    {children}
  </div>;
}
