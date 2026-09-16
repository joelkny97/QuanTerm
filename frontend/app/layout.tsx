import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "QuanTerm · Research",
  description: "Strategy research, portfolio backtests and risk sizing.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
