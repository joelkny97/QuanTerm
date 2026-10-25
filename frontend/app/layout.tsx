import type { Metadata } from "next";
import Link from "next/link";
import { CommandBar } from "../components/shell/command-bar";
import { JobsTray } from "../components/shell/jobs-tray";
import { RailNav } from "../components/shell/rail-nav";
import { UserMenu } from "../components/shell/user-menu";
import { ApiStatus, MarketClocks, StreamStatus, ThemeToggle } from "../components/shell/status";
import "../styles/tokens.css";
import "../styles/base.css";
import "../styles/shell.css";
import "../styles/components.css";
import "../styles/pages.css";

export const metadata: Metadata = {
  title: "QuanTerm",
  description: "Markets, strategy research, backtests and paper portfolios.",
};

// Apply saved theme and rail preferences before first paint.
const PREFERENCES = `try{var d=document.documentElement,t=localStorage.getItem('qt-theme'),r=localStorage.getItem('qt-rail');if(t)d.dataset.theme=t;if(r)d.dataset.rail=r}catch(e){}`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en" data-theme="dark" suppressHydrationWarning>
    <head><script dangerouslySetInnerHTML={{ __html: PREFERENCES }} /></head>
    <body>
      <a className="skip-link" href="#content">Skip to content</a>
      <div className="app-shell">
        <header className="topbar">
          <Link className="brand" href="/" aria-label="QuanTerm home"><span className="brand-mark">Q</span>QuanTerm<small>TERMINAL</small></Link>
          <CommandBar />
          <div className="topbar-end"><MarketClocks /><ThemeToggle /><UserMenu /></div>
        </header>
        <RailNav />
        <main id="content" className="workspace">{children}</main>
        <footer className="statusbar">
          <ApiStatus />
          <StreamStatus />
          <JobsTray />
          <span className="hide-mobile">Yahoo Finance · Alpha Vantage · quotes may be delayed</span>
          <span className="spacer hide-mobile">Paper trading only · no live orders</span>
        </footer>
      </div>
    </body>
  </html>;
}
