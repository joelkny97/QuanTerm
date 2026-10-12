import Link from "next/link";
import { PortfolioSnapshot, RecentReports } from "../components/home-panels";
import { PageHeading, Panel } from "../components/ui/panel";
import { Watchlist } from "../components/watchlist";

const ACTIONS = [
  { code: 'BT', href: '/backtest', label: 'Run a strategy backtest' },
  { code: 'HIST', href: '/data/historical', label: 'Fetch price history' },
  { code: 'TICK', href: '/data/stream', label: 'Stream live ticks' },
  { code: 'OPT', href: '/data/options', label: 'Inspect an options chain' },
  { code: 'PORT', href: '/portfolio', label: 'Manage paper orders' },
  { code: 'STRAT', href: '/strategies', label: 'Build a strategy' },
] as const;

export default function MarketsPage() {
  return <div className="page">
    <PageHeading eyebrow="Markets" title="Market overview" description="Your watchlist, paper portfolio and latest research in one place." />
    <div className="home-grid">
      <div className="span-8"><Watchlist /></div>
      <div className="span-4">
        <Panel title="Quick actions" subtitle="Or press ⌘K and type a command">
          <div className="quick-actions">{ACTIONS.map(action => <Link key={action.code} href={action.href}><b>{action.code}</b><span>{action.label}</span></Link>)}</div>
        </Panel>
      </div>
      <div className="span-6"><PortfolioSnapshot /></div>
      <div className="span-6"><RecentReports /></div>
    </div>
  </div>;
}
