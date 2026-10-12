"use client";
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ErrorBanner } from '../../../components/ui/feedback';
import { Panel } from '../../../components/ui/panel';
import { api } from '../../../lib/api';
import { errorMessage } from '../../../lib/format';

type Item = { id: string; name?: string; symbol?: string; strategy?: string; source?: string; created_at?: string };
type BookDetail = { instruments: Item[]; orders: (Item & { status: string })[] };

const groups = [
  { name: 'Strategies', list: 'v1/strategies', field: 'saved', detail: 'v1/strategies', create: '/strategies' },
  { name: 'Datasets', list: 'v1/datasets', field: 'datasets', detail: 'v1/datasets', create: '/data/historical' },
  { name: 'Paper books', list: 'v1/portfolio-books', field: 'books', detail: 'v1/portfolio-books', create: '/portfolio' },
  { name: 'Saved portfolio books', list: 'v1/books', field: 'portfolios', detail: 'v1/books/portfolios', create: '/library' },
  { name: 'Execution books', list: 'v1/books', field: 'orderbooks', detail: 'v1/books/orderbooks', create: '/library' },
  { name: 'Research reports', list: 'v1/reports', field: 'reports', detail: 'v1/runs', create: '/backtest' },
  { name: 'Paper reports', list: 'v1/paper-runs', field: 'reports', detail: 'v1/paper-runs', create: '/portfolio' },
  { name: 'ML models', list: 'v1/ml/models', field: 'models', detail: 'v1/ml/models', create: '/research', readonly: true },
];
const PAPER_BOOKS = 2;

export default function ObjectsPage() {
  const [group, setGroup] = useState(0);
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState('');
  const [editor, setEditor] = useState('');
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [book, setBook] = useState<BookDetail | null>(null);
  const [component, setComponent] = useState<{ kind: string; id: string } | null>(null);
  const version = useRef(0);
  const current = groups[group];

  useEffect(() => {
    const token = ++version.current;
    setSelected(''); setEditor(''); setBook(null); setComponent(null); setError(''); setStatus(''); setItems([]);
    void api<Record<string, Item[]>>(current.list)
      .then(r => { if (token === version.current) setItems(r[current.field]); })
      .catch(e => { if (token === version.current) setError(errorMessage(e)); });
  }, [current]);

  async function choose(id: string) {
    const token = ++version.current;
    setBusy(true); setError(''); setStatus(''); setComponent(null);
    try {
      const value = await api<Record<string, unknown>>(`${current.detail}/${id}`);
      if (token !== version.current) return;
      setSelected(id);
      setBook(group === PAPER_BOOKS ? value as unknown as BookDetail : null);
      const fields = group === 0 ? ['name', 'definition', 'revision'] : group === 1 ? ['name', 'symbol', 'source', 'interval', 'rows'] : ['name'];
      const editable = fields
        .map(k => [k, value[k] ?? (k === 'name' ? String(value.symbol || value.strategy || current.name) : undefined)] as const)
        .filter(([, v]) => v !== undefined);
      setEditor(JSON.stringify(Object.fromEntries(editable), null, 2));
    } catch (e) { setError(errorMessage(e)); }
    finally { setBusy(false); }
  }

  async function refresh() {
    const result = await api<Record<string, Item[]>>(current.list);
    setItems(result[current.field]);
  }

  async function mutate(remove = false) {
    if (!selected) return;
    const prompt = component ? 'Delete this unexecuted item?' : 'Delete this record? Deleting a research report also deletes its generated books. Historical reports retain snapshots of deleted source objects.';
    if (remove && !window.confirm(prompt)) return;
    setBusy(true); setError(''); setStatus('');
    try {
      const suffix = component ? `/${component.kind}/${component.id}` : '';
      await api(`${current.detail}/${selected}${suffix}`, { method: remove ? 'DELETE' : 'PATCH', ...(remove ? {} : { body: JSON.stringify(JSON.parse(editor)) }) });
      await refresh();
      if (remove && !component) { setSelected(''); setBook(null); setEditor(''); }
      else await choose(selected);
      setStatus(remove ? 'Deleted.' : 'Changes saved.');
    } catch (e) { setError(errorMessage(e)); }
    finally { setBusy(false); }
  }

  function editComponent(kind: 'instruments' | 'orders', item: Item) {
    setComponent({ kind, id: item.id });
    const fields = kind === 'instruments' ? ['symbol', 'kind', 'underlying', 'right', 'expiry', 'strike', 'multiplier'] : ['instrument_id', 'side', 'type', 'quantity', 'limit_price'];
    const raw = item as unknown as Record<string, unknown>;
    setEditor(JSON.stringify(Object.fromEntries(fields.filter(k => raw[k] !== undefined).map(k => [k, raw[k]])), null, 2));
  }

  return <>
    <p className="fineprint">Edit strategies, replace dataset rows, rename books and reports, or delete saved records. Completed simulations retain their original inputs.</p>
    {error && <ErrorBanner>{error}</ErrorBanner>}
    <div className="portfolio-layout">
      <Panel title="Objects">
        <div className="form-body">
          <label>Object type<select disabled={busy} value={group} onChange={e => setGroup(Number(e.target.value))}>{groups.map((g, i) => <option value={i} key={g.name}>{g.name}</option>)}</select></label>
          <Link href={current.create}>Create {current.name.toLowerCase()} →</Link>
        </div>
        <ul className="run-list">{items.map(i => <li key={i.id}><button disabled={busy} className={i.id === selected ? 'selected' : ''} onClick={() => void choose(i.id)}><div><strong>{i.name || i.symbol || i.strategy || current.name}</strong><span>{i.id.slice(0, 8)}</span></div></button></li>)}</ul>
        {!items.length && <p className="empty-small">No saved records.</p>}
      </Panel>
      <Panel title={selected ? (component ? `Edit ${component.kind}` : 'Edit saved object') : 'Editor'} subtitle={selected || undefined}>
        <div className="form-body">
          <p role="status" className="fineprint">{status}</p>
          {selected ? <>
            <label>Editable fields JSON<textarea rows={18} value={editor} disabled={busy} onChange={e => setEditor(e.target.value)} spellCheck={false} /></label>
            <div className="order-actions">
              {!('readonly' in current) && <button className="primary" disabled={busy} onClick={() => void mutate()}>Save changes</button>}
              <button className="secondary" disabled={busy} onClick={() => void mutate(true)}>Delete {component ? 'item' : 'record'}</button>
              {component && <button className="secondary" disabled={busy} onClick={() => void choose(selected)}>Back to book</button>}
            </div>
            {book && !component && <>
              <h3>Instruments</h3>
              <div className="order-actions">{book.instruments.map(i => <button className="secondary" key={i.id} disabled={busy} onClick={() => editComponent('instruments', i)}>{i.symbol} · {i.id.slice(0, 8)}</button>)}</div>
              <h3>Pending orders</h3>
              <div className="order-actions">{book.orders.filter(o => o.status === 'pending').map(o => <button className="secondary" key={o.id} disabled={busy} onClick={() => editComponent('orders', o)}>{o.symbol} · {o.id.slice(0, 8)}</button>)}</div>
            </>}
            <p className="fineprint">Filled/cancelled order history and simulation calculations cannot be edited. Cash can only change before the book has orders. Instruments with holdings or order history cannot be edited or removed.</p>
          </> : <p className="fineprint">Select an object to edit.</p>}
        </div>
      </Panel>
    </div>
  </>;
}
