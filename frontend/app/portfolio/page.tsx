"use client";
import { FormEvent, useEffect, useRef, useState } from 'react';
import { PaperBacktest } from '../../components/paper-backtest';
import { api } from '../../lib/api';
import { WorkspaceHeader } from '../../components/workspace-header';

type Instrument = {id:string; symbol:string; kind:string; quantity:string; multiplier:string; average_cost:string; mark:string|null; mark_time:string|null; market_value:string; unrealized_pnl:string; underlying?:string; right?:string; expiry?:string; strike?:string};
type Order = {id:string; instrument_id:string; symbol:string; side:string; type:string; quantity:string; limit_price:string|null; status:string};
type Fill = {id:string; symbol:string; side:string; quantity:string; price:string; fee:string; multiplier:string; timestamp:string};
type Book = {id:string; name:string; cash:string; equity:string; realized_pnl:string; unrealized_pnl:string; instruments:Instrument[]; orders:Order[]; fills:Fill[]};
const money = (value:string|number) => Number(value).toLocaleString('en-US',{style:'currency',currency:'USD'});
const label = (i:Instrument) => i.kind === 'option' ? `${i.symbol} · ${i.underlying} ${i.expiry} ${i.strike} ${i.right}` : `${i.symbol} · ${i.kind}`;

function PendingOrder({order, disabled, act}: {order:Order; disabled:boolean; act:(action:string, data:object)=>Promise<void>}) {
  const [price,setPrice] = useState(order.limit_price || '');
  const [fee,setFee] = useState('0');
  return <div className="order-actions"><input aria-label={`Fill price ${order.id}`} placeholder="Fill price" type="number" min="0.000001" step="any" value={price} onChange={e=>setPrice(e.target.value)} /><input aria-label={`Fee ${order.id}`} type="number" min="0" step="any" value={fee} onChange={e=>setFee(e.target.value)} /><button className="secondary" disabled={disabled || !price} onClick={()=>void act('fills',{order_id:order.id,price,fee})}>Record fill</button><button className="secondary" disabled={disabled} onClick={()=>void act('cancel',{order_id:order.id})}>Cancel</button></div>;
}

export default function PortfolioPage() {
  const [books,setBooks] = useState<{id:string;name:string}[]>([]);
  const [book,setBook] = useState<Book|null>(null);
  const [error,setError] = useState('');
  const [busy,setBusy] = useState(false);
  const [name,setName] = useState('Research portfolio');
  const [cash,setCash] = useState('100000');
  const [kind,setKind] = useState('stock');
  const [symbol,setSymbol] = useState('AMZN');
  const [underlying,setUnderlying] = useState('AMZN');
  const [right,setRight] = useState('call');
  const [expiry,setExpiry] = useState('');
  const [strike,setStrike] = useState('');
  const [multiplier,setMultiplier] = useState('100');
  const [instrument,setInstrument] = useState('');
  const [side,setSide] = useState('buy');
  const [type,setType] = useState('market');
  const [quantity,setQuantity] = useState('1');
  const [limit,setLimit] = useState('');
  const [mark,setMark] = useState('');
  const version = useRef(0);
  async function refresh() { const data = await api<{books:{id:string;name:string}[]}>('v1/portfolio-books'); setBooks(data.books); }
  useEffect(()=>{ void refresh().catch(e=>setError(String(e))); },[]);
  async function choose(id:string) {
    const request = ++version.current;
    setError(''); setBusy(true);
    try {const value=await api<Book>(`v1/portfolio-books/${id}`);if(request===version.current){setBook(value);setInstrument(value.instruments[0]?.id || '');}}
    catch(e){if(request===version.current)setError(String(e));}
    finally{if(request===version.current)setBusy(false);}
  }
  async function create(event:FormEvent) {
    event.preventDefault();setBusy(true);setError('');
    try {const value=await api<Book>('v1/portfolio-books',{method:'POST',body:JSON.stringify({name,cash})});setBook(value);setInstrument('');await refresh();}
    catch(e){setError(e instanceof Error?e.message:'Unable to create book.');}finally{setBusy(false);}
  }
  async function act(action:string,data:object) {
    if(!book)return;
    setBusy(true);setError('');
    try {const value=await api<Book>(`v1/portfolio-books/${book.id}/${action}`,{method:'POST',body:JSON.stringify(data)});setBook(value);if(!instrument)setInstrument(value.instruments[0]?.id || '');await refresh();}
    catch(e){setError(e instanceof Error?e.message:'Unable to update book.');}finally{setBusy(false);}
  }
  function download() {
    if(!book)return;
    const url=URL.createObjectURL(new Blob([JSON.stringify(book,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download=`portfolio-${book.id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return <><WorkspaceHeader /><main><div className="page-heading"><div><span className="eyebrow">MULTI-INSTRUMENT WORKSPACE</span><h1>Portfolio book</h1><p>Paper positions and order records across stocks, ETFs, crypto and option contracts.</p></div><span className="scope-tag">USD · paper only</span></div>{error&&<p role="alert" className="error-banner">{error}</p>}
    <div className="portfolio-layout"><aside className="results-column"><section className="panel"><form className="form-body" style={{paddingTop:18}} onSubmit={create}><h2>Create book</h2><label>Book name<input value={name} maxLength={80} required onChange={e=>setName(e.target.value)} /></label><label>Starting cash<input type="number" min="1" step="any" value={cash} required onChange={e=>setCash(e.target.value)} /></label><button className="primary" disabled={busy}>Create portfolio</button></form></section><section className="panel"><div className="panel-heading"><h2>Saved portfolios</h2></div><ul className="run-list">{books.map(item=><li key={item.id}><button disabled={busy} className={book?.id===item.id?'selected':''} onClick={()=>void choose(item.id)}>{item.name}</button></li>)}</ul></section></aside>
    <div className="results-column">{book?<><div className="results-heading"><h2>{book.name}</h2><button className="secondary" onClick={download}>Export portfolio JSON</button></div><section className="panel book-summary">{[['Cash',book.cash],['Marked equity',book.equity],['Realized P&L / fees',book.realized_pnl],['Unrealized P&L',book.unrealized_pnl]].map(([key,value])=><div key={key}><span>{key}</span><strong>{money(value)}</strong></div>)}</section>
      <section className="panel"><form className="book-form" onSubmit={e=>{e.preventDefault();void act('instruments',{kind,symbol,underlying,right,expiry,strike,multiplier});}}><h2>Add instrument</h2><label>Instrument type<select value={kind} onChange={e=>setKind(e.target.value)}><option value="stock">Stock</option><option value="etf">ETF</option><option value="crypto">Crypto</option><option value="option">Option contract</option></select></label><label>Instrument symbol<input value={symbol} required maxLength={40} onChange={e=>setSymbol(e.target.value.toUpperCase())} /></label>{kind==='option'&&<><label>Underlying<input value={underlying} required onChange={e=>setUnderlying(e.target.value.toUpperCase())} /></label><label>Option right<select value={right} onChange={e=>setRight(e.target.value)}><option value="call">Call</option><option value="put">Put</option></select></label><label>Expiration<input type="date" value={expiry} required onChange={e=>setExpiry(e.target.value)} /></label><label>Strike<input type="number" step="any" min="0.000001" value={strike} required onChange={e=>setStrike(e.target.value)} /></label><label>Contract multiplier<input type="number" step="any" min="0.000001" value={multiplier} required onChange={e=>setMultiplier(e.target.value)} /></label></>}<button className="primary" disabled={busy}>Add instrument</button></form></section>
      <section className="panel"><div className="panel-heading"><h2>Positions</h2></div><div className="table-scroll"><table><thead><tr><th>Instrument</th><th>Quantity</th><th>Multiplier</th><th>Average cost</th><th>Mark</th><th>Market value</th><th>Unrealized</th><th>Mark time</th></tr></thead><tbody>{book.instruments.map(i=><tr key={i.id}><td>{label(i)}</td><td>{Number(i.quantity)}</td><td>{i.multiplier}</td><td>{money(i.average_cost)}</td><td>{i.mark?money(i.mark):'—'}</td><td>{money(i.market_value)}</td><td>{money(i.unrealized_pnl)}</td><td>{i.mark_time?new Date(i.mark_time).toLocaleString():'Unmarked'}</td></tr>)}</tbody></table></div></section>
      {!!book.instruments.length&&<section className="panel"><form className="book-form" onSubmit={e=>{e.preventDefault();void act('orders',{instrument_id:instrument,side,type,quantity,limit_price:limit});}}><h2>Create paper order</h2><label>Order instrument<select value={instrument} onChange={e=>setInstrument(e.target.value)}>{book.instruments.map(i=><option key={i.id} value={i.id}>{label(i)}</option>)}</select></label><label>Side<select value={side} onChange={e=>setSide(e.target.value)}><option value="buy">Buy</option><option value="sell">Sell</option></select></label><label>Order type<select value={type} onChange={e=>setType(e.target.value)}><option value="market">Market</option><option value="limit">Limit</option></select></label><label>Quantity<input type="number" step="any" min="0.000001" value={quantity} required onChange={e=>setQuantity(e.target.value)} /></label>{type==='limit'&&<label>Limit price<input type="number" step="any" min="0.000001" value={limit} required onChange={e=>setLimit(e.target.value)} /></label>}<button className="primary" disabled={busy}>Add paper order</button><p className="fineprint">Orders remain pending until you record a full fill. Cash and holdings are checked at fill time; pending orders do not reserve balances.</p></form><form className="book-form" onSubmit={e=>{e.preventDefault();void act('marks',{instrument_id:instrument,price:mark});}}><label>Manual mark for selected instrument<input type="number" step="any" min="0.000001" value={mark} required onChange={e=>setMark(e.target.value)} /></label><button className="secondary" disabled={busy}>Update mark</button></form></section>}
      <section className="panel"><div className="panel-heading"><h2>Multi-instrument order book</h2></div><div className="table-scroll"><table><thead><tr><th>Instrument</th><th>Side</th><th>Type</th><th>Quantity</th><th>Limit</th><th>Status</th><th>Paper execution</th></tr></thead><tbody>{book.orders.slice().reverse().map(o=><tr key={o.id}><td>{label(book.instruments.find(i=>i.id===o.instrument_id)!)}</td><td>{o.side}</td><td>{o.type}</td><td>{Number(o.quantity)}</td><td>{o.limit_price?money(o.limit_price):'—'}</td><td>{o.status}</td><td>{o.status==='pending'?<PendingOrder order={o} disabled={busy} act={act} />:'—'}</td></tr>)}</tbody></table></div></section>
      <section className="panel"><div className="panel-heading"><h2>Fill ledger</h2></div><div className="table-scroll"><table><thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Quantity</th><th>Price</th><th>Multiplier</th><th>Fee</th></tr></thead><tbody>{book.fills.slice().reverse().map(f=><tr key={f.id}><td>{new Date(f.timestamp).toLocaleString()}</td><td>{f.symbol}</td><td>{f.side}</td><td>{Number(f.quantity)}</td><td>{money(f.price)}</td><td>{f.multiplier}</td><td>{money(f.fee)}</td></tr>)}</tbody></table></div></section>
      <PaperBacktest key={book.id} book={book} />
      <p className="fineprint">Marks are manual or last recorded fill prices, not current market valuation. Long-only, fully funded USD books; no margin, FX conversion, option exercise/expiry processing, corporate actions, automatic fills or live broker routing. This order book records paper orders, not exchange bid/ask depth.</p>
    </>:<section className="panel empty-results"><h3>Build a portfolio book.</h3><p>Create a book or open a saved portfolio to manage multiple instruments.</p></section>}</div></div>
  </main></>;
}
