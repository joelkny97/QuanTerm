import Link from "next/link";
import { Suspense } from "react";
import { PortfolioSnapshot, RecentReports } from "../components/home-panels";
import { SignalFeed } from "../components/signals-page";
import { TopNews } from "../components/news-page";
import { MarketsBoard } from "../components/markets/markets-board";
import { PageHeading } from "../components/ui/panel";

export default function MarketsPage() {
  return <div className="page">
    <PageHeading eyebrow="Markets" title="Global markets" description="World indices, cross-asset prices, your watchlist and paper portfolio. Press ⌘K and type a symbol, e.g. AAPL <GO>.">
      <div className="export-controls"><Link className="secondary" href="/backtest">New backtest</Link><Link className="secondary" href="/portfolio">Paper portfolio</Link></div>
    </PageHeading>
    <Suspense fallback={<p className="fineprint">Loading markets…</p>}>
      <MarketsBoard>
        <div className="span-4"><PortfolioSnapshot /></div>
        <div className="span-4"><RecentReports /></div>
        <div className="span-4"><SignalFeed /></div>
        <div className="span-8"><TopNews /></div>
      </MarketsBoard>
    </Suspense>
  </div>;
}
