import { BalanceSheetPage } from '../../../components/balance-sheet-page';
import { RouteTabs } from '../../../components/route-tabs';
import { PageHeading } from '../../../components/ui/panel';
import { PORTFOLIO_TABS } from '../../../lib/nav';

export default function BalanceSheet() {
  return <div className="page">
    <PageHeading eyebrow="Personal finance" title="Portfolio" description="Your personal balance sheet: what you own, what you owe, net worth over time and the ratios behind it." />
    <RouteTabs items={PORTFOLIO_TABS} label="Portfolio views" />
    <BalanceSheetPage />
  </div>;
}
