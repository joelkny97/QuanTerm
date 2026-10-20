import { RouteTabs } from '../../components/route-tabs';
import { PageHeading } from '../../components/ui/panel';

const TABS = [
  { href: '/data/historical', label: 'Historical' },
  { href: '/data/live', label: 'Live daily' },
  { href: '/data/fundamentals', label: 'Fundamentals' },
  { href: '/data/events', label: 'Events' },
  { href: '/data/news', label: 'News & social' },
  { href: '/data/graph', label: 'Relationships' },
  { href: '/data/stream', label: 'Tick stream' },
  { href: '/data/options', label: 'Options' },
  { href: '/data/connectors', label: 'Connectors' },
] as const;

export default function DataLayout({ children }: { children: React.ReactNode }) {
  return <div className="page">
    <PageHeading eyebrow="Data desk" title="Market data" description="Fetch history, company fundamentals, corporate events, news and social posts, explore relationships between them, stream ticks, inspect option chains and pull in files, URLs, FRED macro series and crypto candles." />
    <RouteTabs items={TABS} label="Data views" />
    {children}
  </div>;
}
