import { SignalsPage } from '../../components/signals-page';
import { PageHeading } from '../../components/ui/panel';

export default function Signals() {
  return <div className="page">
    <PageHeading eyebrow="Live" title="Strategy signals" description="Armed strategies are re-evaluated after every completed session with the backtest engine. Each signal is the position to hold from the next open." />
    <SignalsPage />
  </div>;
}
