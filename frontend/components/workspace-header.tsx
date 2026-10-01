"use client";


import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "../lib/api";

export function WorkspaceHeader() {
  const path = usePathname();
  const [connection, setConnection] = useState("checking");
  async function refresh() {
    try { await api("health"); setConnection("online"); }
    catch { setConnection("offline"); }
  }
  useEffect(() => { void refresh(); }, []);
  return <header className="topbar">
    <Link className="brand" href="/" aria-label="QuanTerm home"><span className="brand-mark">Q<span>▥</span></span>QuanTerm<span className="brand-tag">RESEARCH</span></Link>
    <nav aria-label="Main navigation">{[["/", "Strategy lab"], ["/data/historical", "Historical data"], ["/data/options", "Options"], ["/data/stream", "Tick stream"], ["/portfolio", "Portfolio book"], ["/library", "Books & reports"], ["/sources", "Sources"], ["/strategies", "Strategy guide"], ["/objects", "Manage objects"]].map(([href, label]) => <Link key={href} href={href} className={path === href ? "active" : ""} aria-current={path === href ? "page" : undefined}>{label}</Link>)}</nav>
    <div className={`connection ${connection}`}><i />{connection === "online" ? "API connected" : connection === "offline" ? "API offline" : "Connecting"}<button title="Refresh connection" aria-label="Refresh connection" onClick={refresh}>↻</button></div>
  </header>;
}
