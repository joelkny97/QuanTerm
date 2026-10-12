"use client";
import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { CLOCKS, isOpen, localTime } from '../../lib/market-hours';
import { useStreamStatus } from '../../lib/market-socket';
import { Icon } from './icons';

/** Exchange clocks; render after mount so server HTML never disagrees with the browser clock. */
export function MarketClocks() {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    setNow(new Date());
    const timer = setInterval(() => setNow(new Date()), 30_000);
    return () => clearInterval(timer);
  }, []);
  return <div className="clocks" aria-label="Exchange clocks">
    {CLOCKS.map(exchange => {
      const open = now ? isOpen(exchange, now) : false;
      return <span key={exchange.code} className={`clock ${open ? 'open' : ''}`} title={`${exchange.code} ${open ? 'open' : 'closed'} · regular session, holidays not modeled`}>
        <i /><b>{exchange.code}</b>{now ? localTime(now, exchange.timeZone) : '--:--'}
      </span>;
    })}
  </div>;
}

type Connection = 'checking' | 'online' | 'offline';

/** Single health check for the whole shell; rechecks every 30 seconds. */
export function ApiStatus() {
  const [state, setState] = useState<Connection>('checking');
  async function refresh() {
    try { await api('health'); setState('online'); }
    catch { setState('offline'); }
  }
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), 30_000);
    return () => clearInterval(timer);
  }, []);
  return <span className="api-status">
    <i className={`status-dot ${state === 'online' ? 'ok' : state === 'offline' ? 'bad' : 'warn'}`} aria-hidden="true" />
    {state === 'online' ? 'API connected' : state === 'offline' ? 'API offline' : 'Connecting'}
    <button type="button" title="Recheck connection" aria-label="Refresh connection" onClick={() => void refresh()}>↻</button>
  </span>;
}

export function ThemeToggle() {
  function toggle() {
    const root = document.documentElement;
    const next = root.dataset.theme === 'light' ? 'dark' : 'light';
    root.dataset.theme = next;
    try { localStorage.setItem('qt-theme', next); } catch { /* Preference is optional. */ }
  }
  return <button type="button" className="icon-button theme-toggle" aria-label="Toggle light and dark theme" title="Toggle theme" onClick={toggle}>
    <Icon name="sun" />
  </button>;
}

/** Market stream connection. Idle until a page subscribes to live prices. */
export function StreamStatus() {
  const { socket, upstream } = useStreamStatus();
  const state = socket === 'open' ? (upstream === 'connected' ? 'ok' : 'warn') : socket === 'offline' ? 'bad' : socket === 'connecting' ? 'warn' : 'idle';
  const text = socket === 'open' ? (upstream === 'connected' ? 'Stream live' : 'Stream polling') : socket === 'offline' ? 'Stream offline' : socket === 'connecting' ? 'Stream connecting' : 'Stream idle';
  return <span className="api-status" title="Live market stream (python -m services.stream.server)"><i className={`status-dot ${state}`} aria-hidden="true" />{text}</span>;
}
