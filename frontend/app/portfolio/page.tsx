"use client";
import { FormEvent, useEffect, useMemo, useRef, useState } from 'react';
import { AllocationChart } from '../../components/allocation-chart';
import { PortfolioGreeks } from "../../components/portfolio-greeks";
import { PaperBacktest } from '../../components/paper-backtest';
import { EmptyState, ErrorBanner } from '../../components/ui/feedback';
import { PageHeading, Panel } from '../../components/ui/panel';
import { RouteTabs } from '../../components/route-tabs';
import { PORTFOLIO_TABS } from '../../lib/nav';
import { ButtonTabs } from '../../components/ui/tabs';
import { api } from '../../lib/api';
import { downloadJson } from '../../lib/download';
import { errorMessage, money, signedPercent, tone } from '../../lib/format';
import { useLiveTicks } from '../../lib/market-socket';
import { instrumentLabel, livePosition, MARKET_KINDS, type Book, type Order } from '../../lib/portfolio';

const TABS = [['positions', 'Positions'], ['greeks', 'Greeks'], ['orders', 'Orders'], ['fills', 'Fills'], ['allocation', 'Allocation'], ['backtest', 'Backtest']] as const;
type Tab = typeof TABS[number][0];

function PendingOrder({ order, disabled, act }: { order: Order; disabled: boolean; act: (action: string, data: object) => Promise<void> }) {
  const [price, setPrice] = useState(order.limit_price || '');
  const [fee, setFee] = useState('0');
  return <div className="order-actions">
    <input aria-label={`Fill price ${order.id}`} placeholder="Fill price" type="number" min="0.000001" step="any" value={price} onChange={e => setPrice(e.target.value)} />
    <input aria-label={`Fee ${order.id}`} type="number" min="0" step="any" value={fee} onChange={e => setFee(e.target.value)} />
    <button className="secondary" disabled={disabled || !price} onClick={() => void act('fills', { order_id: order.id, price, fee })}>Record fill</button>
    <button className="secondary" disabled={disabled} onClick={() => void act('cancel', { order_id: order.id })}>Cancel</button>
  </div>;
}

export default function PortfolioPage() {
  const [books, setBooks] = useState<{ id: string; name: string }[]>([]);
  const [book, setBook] = useState<Book | null>(null);
  const [tab, setTab] = useState<Tab>('positions');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState('Research portfolio');
  const [cash, setCash] = useState('100000');
  const [kind, setKind] = useState('stock');
  const [symbol, setSymbol] = useState('AMZN');
  const [underlying, setUnderlying] = useState('AMZN');
  const [right, setRight] = useState('call');
  const [expiry, setExpiry] = useState('');
  const [strike, setStrike] = useState('');
  const [multiplier, setMultiplier] = useState('100');
  const [instrument, setInstrument] = useState('');
  const [side, setSide] = useState('buy');
  const [type, setType] = useState('market');
  const [quantity, setQuantity] = useState('1');
  const [limit, setLimit] = useState('');
  const [mark, setMark] = useState('');
  const version = useRef(0);

  async function refresh() { const data = await api<{ books: { id: string; name: string }[] }>('v1/portfolio-books'); setBooks(data.books); }
  useEffect(() => { void refresh().catch(e => setError(errorMessage(e))); }, []);

  async function choose(id: string) {
    const request = ++version.current;
    setError(''); setBusy(true);
    try { const value = await api<Book>(`v1/portfolio-books/${id}`); if (request === version.current) { setBook(value); setInstrument(value.instruments[0]?.id || ''); } }
    catch (e) { if (request === version.current) setError(errorMessage(e)); }
    finally { if (request === version.current) setBusy(false); }
  }
  async function create(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try { const value = await api<Book>('v1/portfolio-books', { method: 'POST', body: JSON.stringify({ name, cash }) }); setBook(value); setInstrument(''); setTab('positions'); await refresh(); }
    catch (e) { setError(errorMessage(e, 'Unable to create book.')); } finally { setBusy(false); }
  }
  async function act(action: string, data: object) {
    if (!book) return;
    setBusy(true); setError('');
    try { const value = await api<Book>(`v1/portfolio-books/${book.id}/${action}`, { method: 'POST', body: JSON.stringify(data) }); setBook(value); if (!instrument) setInstrument(value.instruments[0]?.id || ''); await refresh(); }
    catch (e) { setError(errorMessage(e, 'Unable to update book.')); } finally { setBusy(false); }
  }

  const marketSymbols = useMemo(() => book ? [...new Set(book.instruments.filter(i => MARKET_KINDS.includes(i.kind) && Number(i.quantity) !== 0).map(i => i.symbol))] : [], [book]);
  const ticks = useLiveTicks(marketSymbols);
  // Ticks mutate a shared map, so live values are recomputed on every render (bounded to 100 instruments).
  const live = new Map((book?.instruments ?? []).map(item => [item.id, livePosition(item, ticks.get(item.symbol))]));
  const liveValue = book ? [...live.values()].reduce((sum, item) => sum + item.market_value, 0) : 0;
  const liveUnrealized = book ? [...live.values()].reduce((sum, item) => sum + item.unrealized_pnl, 0) : 0;
  const anyLive = [...live.values()].some(item => item.live);
  const rawSlices = book ? [...book.instruments.filter(i => Number(i.quantity) !== 0).map(i => ({ name: i.symbol, value: Math.round((live.get(i.id)?.market_value ?? 0) * 100) / 100 })), { name: 'Cash', value: Number(book.cash) }] : [];
  const sliceKey = JSON.stringify(rawSlices);
  // Rebuild the chart only when rounded weights change.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const slices = useMemo(() => rawSlices, [sliceKey]);

  return <div className="page">
    <PageHeading eyebrow="Paper trading" title="Portfolio" description="Paper positions and order records across stocks, ETFs, crypto and option contracts."><span className="scope-tag">USD · paper only</span></PageHeading>
    <RouteTabs items={PORTFOLIO_TABS} label="Portfolio views" />
    {error && <ErrorBanner>{error}</ErrorBanner>}
    <div className="portfolio-layout">
      <aside className="results-column">
        <Panel title="Create book"><form className="form-body" onSubmit={create}>
          <label>Book name<input value={name} maxLength={80} required onChange={e => setName(e.target.value)} /></label>
          <label>Starting cash<input type="number" min="1" step="any" value={cash} required onChange={e => setCash(e.target.value)} /></label>
          <button className="primary" disabled={busy}>Create portfolio</button>
        </form></Panel>
        <Panel title="Saved portfolios">
          <ul className="run-list">{books.map(item => <li key={item.id}><button disabled={busy} className={book?.id === item.id ? 'selected' : ''} onClick={() => void choose(item.id)}>{item.name}</button></li>)}</ul>
          {!books.length && <p className="empty-small">No saved books yet.</p>}
        </Panel>
      </aside>
      <div className="results-column">{book ? <>
        <div className="results-heading"><h2>{book.name}</h2><div className="export-controls">
          <button className="secondary" disabled={busy || !marketSymbols.length} onClick={() => void act('live-marks', {})} title="Save the newest market quotes as marks for held stocks, ETFs and crypto">Apply market marks</button>
          <button className="secondary" onClick={() => downloadJson(`portfolio-${book.id}.json`, book)}>Export portfolio JSON</button>
        </div></div>
        <section className="panel book-summary">
          <div><span>Cash</span><strong>{money(book.cash)}</strong></div>
          <div><span>Marked equity</span><strong>{money(book.equity)}</strong></div>
          <div><span>Realized P&amp;L / fees</span><strong className={tone(Number(book.realized_pnl))}>{money(book.realized_pnl)}</strong></div>
          <div><span>Unrealized P&amp;L</span><strong className={tone(Number(book.unrealized_pnl))}>{money(book.unrealized_pnl)}</strong></div>
          {anyLive && <div><span>Live equity</span><strong>{money(Number(book.cash) + liveValue)}</strong></div>}
          {anyLive && <div><span>Live unrealized</span><strong className={tone(liveUnrealized)}>{money(liveUnrealized)}</strong></div>}
        </section>
        <ButtonTabs label="Book views" items={TABS} active={tab} onSelect={setTab} />

        {tab === 'positions' && <>
          <Panel title="Positions" subtitle={anyLive ? 'Live column uses the market stream; book marks are unchanged until you apply market marks.' : 'Book marks are manual or last fill prices.'}>
            <div className="table-scroll"><table><thead><tr><th>Instrument</th><th>Quantity</th><th>Avg cost</th><th>Book mark</th><th>Live</th><th>Market value</th><th>Unrealized</th><th>Mark time</th></tr></thead>
              <tbody>{book.instruments.map(i => { const value = live.get(i.id)!; return <tr key={i.id}>
                <td>{instrumentLabel(i)}</td><td>{Number(i.quantity)}</td><td>{money(i.average_cost)}</td><td>{i.mark ? money(i.mark) : '—'}</td>
                <td>{value.live ? money(value.mark!) : '—'}</td><td>{money(value.market_value)}</td><td className={tone(value.unrealized_pnl)}>{money(value.unrealized_pnl)}</td>
                <td>{i.mark_time ? new Date(i.mark_time).toLocaleString() : 'Unmarked'}</td></tr>; })}</tbody></table>
              {!book.instruments.length && <p className="empty-small">Add an instrument to start trading on paper.</p>}</div>
          </Panel>
          <Panel title="Add instrument"><form className="book-form" onSubmit={e => { e.preventDefault(); void act('instruments', { kind, symbol, underlying, right, expiry, strike, multiplier }); }}>
            <label>Instrument type<select value={kind} onChange={e => setKind(e.target.value)}><option value="stock">Stock</option><option value="etf">ETF</option><option value="crypto">Crypto</option><option value="option">Option contract</option></select></label>
            <label>Instrument symbol<input value={symbol} required maxLength={40} onChange={e => setSymbol(e.target.value.toUpperCase())} /></label>
            {kind === 'option' && <>
              <label>Underlying<input value={underlying} required onChange={e => setUnderlying(e.target.value.toUpperCase())} /></label>
              <label>Option right<select value={right} onChange={e => setRight(e.target.value)}><option value="call">Call</option><option value="put">Put</option></select></label>
              <label>Expiration<input type="date" value={expiry} required onChange={e => setExpiry(e.target.value)} /></label>
              <label>Strike<input type="number" step="any" min="0.000001" value={strike} required onChange={e => setStrike(e.target.value)} /></label>
              <label>Contract multiplier<input type="number" step="any" min="0.000001" value={multiplier} required onChange={e => setMultiplier(e.target.value)} /></label>
            </>}
            <button className="primary" disabled={busy}>Add instrument</button>
          </form>
          {!!book.instruments.length && <form className="book-form" onSubmit={e => { e.preventDefault(); void act('marks', { instrument_id: instrument, price: mark }); }}>
            <label>Mark instrument<select value={instrument} onChange={e => setInstrument(e.target.value)}>{book.instruments.map(i => <option key={i.id} value={i.id}>{instrumentLabel(i)}</option>)}</select></label>
            <label>Manual mark<input type="number" step="any" min="0.000001" value={mark} required onChange={e => setMark(e.target.value)} /></label>
            <button className="secondary" disabled={busy}>Update mark</button>
          </form>}</Panel>
        </>}

        {tab === 'orders' && <>
          {book.instruments.length ? <Panel title="Create paper order"><form className="book-form" onSubmit={e => { e.preventDefault(); void act('orders', { instrument_id: instrument, side, type, quantity, limit_price: limit }); }}>
            <label>Order instrument<select value={instrument} onChange={e => setInstrument(e.target.value)}>{book.instruments.map(i => <option key={i.id} value={i.id}>{instrumentLabel(i)}</option>)}</select></label>
            <label>Side<select value={side} onChange={e => setSide(e.target.value)}><option value="buy">Buy</option><option value="sell">Sell</option></select></label>
            <label>Order type<select value={type} onChange={e => setType(e.target.value)}><option value="market">Market</option><option value="limit">Limit</option></select></label>
            <label>Quantity<input type="number" step="any" min="0.000001" value={quantity} required onChange={e => setQuantity(e.target.value)} /></label>
            {type === 'limit' && <label>Limit price<input type="number" step="any" min="0.000001" value={limit} required onChange={e => setLimit(e.target.value)} /></label>}
            <button className="primary" disabled={busy}>Add paper order</button>
            <p className="fineprint">Orders remain pending until you record a full fill. Cash and holdings are checked at fill time; pending orders do not reserve balances.</p>
          </form></Panel> : <p className="fineprint">Add an instrument on the Positions tab before creating orders.</p>}
          <Panel title="Order book"><div className="table-scroll"><table><thead><tr><th>Instrument</th><th>Side</th><th>Type</th><th>Quantity</th><th>Limit</th><th>Status</th><th>Paper execution</th></tr></thead>
            <tbody>{book.orders.slice().reverse().map(o => <tr key={o.id}><td>{instrumentLabel(book.instruments.find(i => i.id === o.instrument_id)!)}</td><td>{o.side}</td><td>{o.type}</td><td>{Number(o.quantity)}</td><td>{o.limit_price ? money(o.limit_price) : '—'}</td><td>{o.status}</td><td>{o.status === 'pending' ? <PendingOrder order={o} disabled={busy} act={act} /> : '—'}</td></tr>)}</tbody></table>
            {!book.orders.length && <p className="empty-small">No paper orders yet.</p>}</div></Panel>
        </>}

        {tab === 'fills' && <Panel title="Fill ledger"><div className="table-scroll"><table><thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Quantity</th><th>Price</th><th>Multiplier</th><th>Fee</th></tr></thead>
          <tbody>{book.fills.slice().reverse().map(f => <tr key={f.id}><td>{new Date(f.timestamp).toLocaleString()}</td><td>{f.symbol}</td><td>{f.side}</td><td>{Number(f.quantity)}</td><td>{money(f.price)}</td><td>{f.multiplier}</td><td>{money(f.fee)}</td></tr>)}</tbody></table>
          {!book.fills.length && <p className="empty-small">Recorded fills appear here.</p>}</div></Panel>}

        {tab === 'allocation' && <Panel title="Allocation" subtitle={anyLive ? 'Weights use live prices where streamed' : 'Weights use book marks'}>
          {slices.some(slice => slice.value > 0) ? <AllocationChart title={`${book.name} allocation`} slices={slices} /> : <p className="empty-small">Nothing to allocate yet.</p>}
          <div className="table-scroll"><table><thead><tr><th>Holding</th><th>Value</th><th>Weight</th></tr></thead><tbody>{(() => {
            const total = slices.reduce((sum, slice) => sum + Math.max(slice.value, 0), 0);
            return slices.map(slice => <tr key={slice.name}><td>{slice.name}</td><td>{money(slice.value)}</td><td>{total ? signedPercent((slice.value / total) * 100).replace('+', '') : '—'}</td></tr>);
          })()}</tbody></table></div>
        </Panel>}

        {tab === 'greeks' && <PortfolioGreeks bookId={book.id} />}
        {tab === 'backtest' && <PaperBacktest key={book.id} book={book} />}
        <p className="fineprint">Marks are manual, last fill prices or applied market quotes. Long-only, fully funded USD books; no margin, FX conversion, option exercise/expiry processing, corporate actions, automatic fills or live broker routing. This order book records paper orders, not exchange bid/ask depth.</p>
      </> : <EmptyState title="Build a portfolio book.">Create a book or open a saved portfolio to manage multiple instruments.</EmptyState>}</div>
    </div>
  </div>;
}
