"use client";

import Link from 'next/link';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../../lib/api';
import { errorMessage, signedPercent, tone } from '../../lib/format';
import { useLiveTicks, type Tick } from '../../lib/market-socket';
import { movers, priceDigits, withLive, type InstrumentDetail, type MarketRow, type Overview } from '../../lib/markets';
import { StockChart } from '../stock-chart';
import { Panel } from '../ui/panel';
import { Sparkline } from '../ui/sparkline';
import { ButtonTabs } from '../ui/tabs';

const REFRESH_MS = 60_000;

/** REST snapshot of a market group, refreshed every minute; live ticks overlay it. */
function useOverview(query: string | null) {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await api<Overview>(`v1/markets/overview?${query}`, { signal: controller.signal });
        setData(value); setError('');
      } catch (error) { if (!controller.signal.aborted) setError(errorMessage(error, 'Market data unavailable.')); }
      if (!controller.signal.aborted) timer = setTimeout(load, REFRESH_MS);
    }
    setData(null);
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [query]);
  return { data, error };
}

function format(value: number | null, digits: number) {
  return value === null || !Number.isFinite(value) ? '—' : value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Price cell that briefly flashes green/red when a live tick moves it. */
function LivePrice({ value, digits }: { value: number | null; digits: number }) {
  const previous = useRef(value);
  const [flash, setFlash] = useState('');
  useEffect(() => {
    if (value !== null && previous.current !== null && value !== previous.current) {
      setFlash(value > previous.current ? 'flash-up' : 'flash-down');
      const timer = setTimeout(() => setFlash(''), 700);
      previous.current = value;
      return () => clearTimeout(timer);
    }
    previous.current = value;
  }, [value]);
  return <span className={`price ${flash}`}>{format(value, digits)}</span>;
}

function SessionBadge({ row }: { row: MarketRow }) {
  return <span className={`session ${row.session.state}`} title={`${row.exchange} ${row.session.state} · local ${row.session.local_time} · regular hours, holidays not modeled`}>
    <i aria-hidden="true" />{row.session.local_time}
  </span>;
}

function MarketTable({ rows, ticks, selected, onSelect, label }: { rows: MarketRow[]; ticks: ReadonlyMap<string, Tick>; selected?: string; onSelect: (symbol: string) => void; label: string }) {
  return <div className="table-scroll market-table">
    <table aria-label={label}>
      <thead><tr><th>Instrument</th><th className="hide-narrow">Trend</th><th>Last</th><th>Chg %</th><th className="hide-narrow">Session</th></tr></thead>
      <tbody>{rows.map(row => {
        const quote = withLive(row, ticks.get(row.symbol));
        return <tr key={row.symbol} className={row.symbol === selected ? 'selected' : ''}>
          <td><button type="button" className="instrument" onClick={() => onSelect(row.symbol)}><strong>{row.name}</strong><span>{row.symbol}{row.status === 'stale' ? ' · stale' : ''}</span></button></td>
          <td className="hide-narrow"><Sparkline values={row.spark} /></td>
          <td>{row.status === 'error' ? <span className="muted" title={row.error}>n/a</span> : <LivePrice value={quote.price} digits={priceDigits(row, quote.price)} />}</td>
          <td className={tone(quote.change_percent)}>{signedPercent(quote.change_percent)}</td>
          <td className="hide-narrow"><SessionBadge row={row} /></td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

export function TickerStrip({ onSelect }: { onSelect: (symbol: string) => void }) {
  const { data } = useOverview('group=headline');
  const rows = data?.rows ?? [];
  const ticks = useLiveTicks(useMemo(() => rows.map(row => row.symbol), [rows]));
  const items = rows.map(row => {
    const quote = withLive(row, ticks.get(row.symbol));
    return <button type="button" key={row.symbol} className="strip-item" onClick={() => onSelect(row.symbol)}>
      <b>{row.name}</b><span className="price">{format(quote.price, priceDigits(row, quote.price))}</span><span className={tone(quote.change_percent)}>{signedPercent(quote.change_percent)}</span>
    </button>;
  });
  return <section className="ticker-strip" aria-label="Headline markets">
    {rows.length ? <div className="strip-track">{items}<span className="strip-copy" aria-hidden="true">{items}</span></div> : <p className="muted">Loading markets…</p>}
  </section>;
}

const REGIONS = [['americas', 'Americas'], ['emea', 'EMEA'], ['apac', 'Asia-Pacific']] as const;

export function WorldIndices({ data, error, selected, onSelect }: { data: Overview | null; error: string; selected: string; onSelect: (symbol: string) => void }) {
  const [region, setRegion] = useState<typeof REGIONS[number][0]>('americas');
  const rows = useMemo(() => (data?.rows ?? []).filter(row => row.region === region), [data, region]);
  const ticks = useLiveTicks(useMemo(() => rows.map(row => row.symbol), [rows]));
  return <Panel title="World indices" subtitle={data ? `Snapshot ${new Date(data.as_of).toLocaleTimeString()} · live where streamed` : 'Loading…'}
    actions={<ButtonTabs label="Region" items={REGIONS} active={region} onSelect={setRegion} />}>
    {error && <p className="empty-small negative">{error}</p>}
    <MarketTable label="World indices" rows={rows} ticks={ticks} selected={selected} onSelect={onSelect} />
  </Panel>;
}

const ASSETS = [['fx', 'FX'], ['rates', 'Rates'], ['commodities', 'Commodities'], ['crypto', 'Crypto'], ['futures', 'Futures']] as const;

export function CrossAsset({ selected, onSelect }: { selected: string; onSelect: (symbol: string) => void }) {
  const [group, setGroup] = useState<typeof ASSETS[number][0]>('fx');
  const { data, error } = useOverview(`group=${group}`);
  const rows = data?.rows ?? [];
  const ticks = useLiveTicks(useMemo(() => rows.map(row => row.symbol), [rows]));
  return <Panel title="Cross-asset" actions={<ButtonTabs label="Asset class" items={ASSETS} active={group} onSelect={setGroup} />}>
    {error && <p className="empty-small negative">{error}</p>}
    {data ? <MarketTable label="Cross-asset" rows={rows} ticks={ticks} selected={selected} onSelect={onSelect} /> : <p className="empty-small">Loading…</p>}
  </Panel>;
}

export function Movers({ data, onSelect }: { data: Overview | null; onSelect: (symbol: string) => void }) {
  const rows = data?.rows ?? [];
  const ticks = useLiveTicks(useMemo(() => rows.map(row => row.symbol), [rows]));
  const ranked = movers(rows.map(row => ({ row, ...withLive(row, ticks.get(row.symbol)) })), 4);
  const list = (items: typeof ranked.up, label: string) => <div><span className="section-label">{label}</span><ul className="movers-list">
    {items.map(item => <li key={item.row.symbol}><button type="button" onClick={() => onSelect(item.row.symbol)}><span>{item.row.name}</span><b className={tone(item.change_percent)}>{signedPercent(item.change_percent)}</b></button></li>)}
    {!items.length && <li className="muted">—</li>}
  </ul></div>;
  return <Panel title="Index movers" subtitle="Largest moves across world indices"><div className="movers">{list(ranked.up, 'Leaders')}{list(ranked.down, 'Laggards')}</div></Panel>;
}

export function InstrumentChart({ symbol }: { symbol: string }) {
  const [detail, setDetail] = useState<InstrumentDetail | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const value = await api<InstrumentDetail>(`v1/instruments/${encodeURIComponent(symbol)}`, { signal: controller.signal });
        setDetail(value); setError(value.status === 'error' ? value.error ?? 'Quote unavailable.' : '');
      } catch (error) { if (!controller.signal.aborted) setError(errorMessage(error, 'Instrument unavailable.')); }
      if (!controller.signal.aborted) timer = setTimeout(load, REFRESH_MS);
    }
    setDetail(null); setError('');
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [symbol]);
  const ticks = useLiveTicks(useMemo(() => [symbol], [symbol]));
  const quote = detail ? withLive(detail, ticks.get(symbol)) : null;
  const encoded = encodeURIComponent(symbol);
  return <Panel className="instrument-panel" title={detail ? `${detail.name} · ${detail.symbol}` : symbol}
    subtitle={detail ? `${detail.exchange} · ${detail.currency} · ${detail.session.state} (local ${detail.session.local_time})${quote?.live ? ' · live' : ''}` : 'Loading…'}
    actions={<div className="export-controls"><Link className="secondary" href={`/backtest?symbol=${encoded}`}>Backtest</Link><Link className="secondary" href={`/data/historical?symbol=${encoded}`}>History</Link><Link className="secondary" href={`/data/options?symbol=${encoded}`}>Options</Link></div>}>
    {detail && quote && <div className="live-quote">
      <strong><LivePrice value={quote.price} digits={priceDigits(detail, quote.price)} /></strong>
      <span className={tone(quote.change)}>{quote.change === null ? '' : `${quote.change >= 0 ? '+' : ''}${format(quote.change, priceDigits(detail, quote.price))}`} {signedPercent(quote.change_percent)}</span>
      <span>Prev close {format(detail.previous_close ?? null, priceDigits(detail, quote.price))}</span>
    </div>}
    {error && <p className="empty-small negative">{error}</p>}
    {detail && detail.rows.length > 1 ? <StockChart symbol={detail.symbol} rows={detail.rows} intraday intervalSeconds={300} /> : <div className="live-empty">{detail ? 'No intraday bars for the latest session.' : 'Loading chart…'}</div>}
  </Panel>;
}
