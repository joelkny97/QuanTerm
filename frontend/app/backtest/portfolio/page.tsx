import { PortfolioBacktestPage } from '../../../components/portfolio-backtest-page';
import { PageHeading } from '../../../components/ui/panel';

export default function PortfolioBacktest() {
  return <div className="page">
    <PageHeading eyebrow="Strategy research" title="Portfolio backtest" description="Cross-sectional strategies across a universe: target weights, scheduled rebalancing, next-open fills and costs." />
    <PortfolioBacktestPage />
  </div>;
}
