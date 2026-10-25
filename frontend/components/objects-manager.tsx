"use client";

import { FormEvent, Fragment, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import { ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

type Item = Record<string, any> & { id: string };
type Editor = 'strategy' | 'book';
interface Kind {
  key: string; label: string; list: string; field: string; detail: string; create: string;
  columns: { label: string; value: (item: Item) => ReactNode }[];
  rename?: boolean; editor?: Editor; note?: string;
}

const date = (value?: string) => value ? new Date(value).toLocaleString() : '—';
const percent = (value: unknown) => typeof value === 'number' ? `${(value * 100).toFixed(2)}%` : '—';

/** Every kind of saved work, the list it comes from and what can be changed. All of it is private to the signed-in user. */
const KINDS: Kind[] = [
  { key: 'strategies', label: 'Strategies', list: 'v1/strategies', field: 'saved', detail: 'v1/strategies', create: '/strategies', rename: true, editor: 'strategy',
    columns: [{ label: 'Rule', value: item => item.definition?.kind ?? '—' }, { label: 'Revision', value: item => item.revision }, { label: 'Created', value: item => date(item.created_at) }] },
  { key: 'datasets', label: 'Datasets', list: 'v1/datasets', field: 'datasets', detail: 'v1/datasets', create: '/data/historical', rename: true,
    columns: [{ label: 'Symbol', value: item => item.symbol }, { label: 'Source', value: item => item.source }, { label: 'Rows', value: item => item.row_count?.toLocaleString() ?? '—' }, { label: 'Created', value: item => date(item.created_at) }] },
  { key: 'paper-books', label: 'Paper books', list: 'v1/portfolio-books', field: 'books', detail: 'v1/portfolio-books', create: '/portfolio', rename: true, editor: 'book',
    columns: [{ label: 'Updated', value: item => date(item.updated_at) }],
    note: 'Starting cash can only change before the book has orders. Instruments with holdings or order history, and filled or cancelled orders, cannot be edited.' },
  { key: 'portfolios', label: 'Saved portfolio books', list: 'v1/books', field: 'portfolios', detail: 'v1/books/portfolios', create: '/library', rename: true,
    columns: [{ label: 'Symbol', value: item => item.symbol }, { label: 'From run', value: item => item.run_id?.slice(0, 8) }, { label: 'Created', value: item => date(item.created_at) }] },
  { key: 'orderbooks', label: 'Execution books', list: 'v1/books', field: 'orderbooks', detail: 'v1/books/orderbooks', create: '/library', rename: true,
    columns: [{ label: 'Symbol', value: item => item.symbol }, { label: 'From run', value: item => item.run_id?.slice(0, 8) }, { label: 'Created', value: item => date(item.created_at) }] },
  { key: 'reports', label: 'Research reports', list: 'v1/reports', field: 'reports', detail: 'v1/runs', create: '/backtest', rename: true,
    columns: [{ label: 'Symbol', value: item => item.symbol }, { label: 'Strategy', value: item => item.strategy }, { label: 'Return', value: item => percent(item.metrics?.total_return) }, { label: 'Created', value: item => date(item.created_at) }],
    note: 'Deleting a research report also deletes the books generated from it. Completed simulations keep their original inputs.' },
  { key: 'paper-runs', label: 'Paper reports', list: 'v1/paper-runs', field: 'reports', detail: 'v1/paper-runs', create: '/portfolio', rename: true,
    columns: [{ label: 'Strategy', value: item => item.strategy }, { label: 'Book', value: item => item.book_id?.slice(0, 8) }, { label: 'Created', value: item => date(item.created_at) }] },
  { key: 'models', label: 'ML models', list: 'v1/ml/models', field: 'models', detail: 'v1/ml/models', create: '/research',
    columns: [{ label: 'Symbol', value: item => item.symbol }, { label: 'Task', value: item => item.task }, { label: 'Model', value: item => item.model }, { label: 'Created', value: item => date(item.created_at) }] },
];

const LIST_LIMIT = 200;  // the list endpoints return the newest 200
const singular = (kind: Kind) => kind.label.toLowerCase().replace(/^ml /, 'ML ').replace(/ies$/, 'y').replace(/s$/, '');
const nameOf = (kind: Kind, item: Item) => String(item.name || item.symbol || item.strategy || singular(kind));
const counted = (items?: Item[]) => items === undefined ? '…' : items.length >= LIST_LIMIT ? `${LIST_LIMIT}+` : items.length;

function initialKind(): string {
  if (typeof window === 'undefined') return KINDS[0].key;
  const wanted = new URLSearchParams(window.location.search).get('type');
  return KINDS.some(kind => kind.key === wanted) ? wanted! : KINDS[0].key;
}

/** Library → Manage objects: one table per kind of saved work with rename, edit and delete per row, and bulk delete. */
export function ObjectsManager() {
  const [kindKey, setKindKey] = useState(KINDS[0].key);
  const [lists, setLists] = useState<Record<string, Item[] | undefined>>({});
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(null);
  const [open, setOpen] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const kind = KINDS.find(found => found.key === kindKey)!;

  const load = useCallback(async () => {
    const sources = [...new Set(KINDS.map(entry => entry.list))];
    const replies = await Promise.all(sources.map(source => api<Record<string, Item[]>>(source).then(reply => [source, reply] as const, () => [source, null] as const)));
    const byList = Object.fromEntries(replies);
    setLists(Object.fromEntries(KINDS.map(entry => [entry.key, byList[entry.list]?.[entry.field]])));
  }, []);
  useEffect(() => { setKindKey(initialKind()); load().catch(failure => setError(errorMessage(failure))); }, [load]);

  function choose(key: string) {
    setKindKey(key); setSelected(new Set()); setRenaming(null); setOpen(''); setQuery(''); setNotice(''); setError('');
    try { window.history.replaceState(null, '', `?type=${key}`); } catch { /* address bar is cosmetic */ }
  }

  async function run(work: () => Promise<unknown>, done: string) {
    setBusy(true); setError(''); setNotice('');
    try { await work(); await load(); setNotice(done); return true; }
    catch (failure) { setError(errorMessage(failure)); await load().catch(() => undefined); return false; }
    finally { setBusy(false); }
  }

  const items = lists[kind.key] ?? [];
  const shown = useMemo(() => {
    const text = query.trim().toLowerCase();
    return text ? items.filter(item => [nameOf(kind, item), item.id, item.symbol, item.strategy].some(value => String(value ?? '').toLowerCase().includes(text))) : items;
  }, [items, kind, query]);
  const allShown = shown.length > 0 && shown.every(item => selected.has(item.id));

  function toggle(id: string) {
    setSelected(current => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  }

  async function remove(ids: string[]) {
    const names = ids.map(id => nameOf(kind, items.find(item => item.id === id) ?? { id }));
    if (!confirm(`Delete ${ids.length === 1 ? `"${names[0]}"` : `${ids.length} ${kind.label.toLowerCase()}`}? This cannot be undone.${kind.note?.startsWith('Deleting') ? `\n\n${kind.note}` : ''}`)) return;
    const failed: string[] = [];
    await run(async () => {
      for (const id of ids) {
        try { await api(`${kind.detail}/${id}`, { method: 'DELETE' }); }
        catch (failure) { failed.push(`${nameOf(kind, items.find(item => item.id === id) ?? { id })}: ${errorMessage(failure)}`); }
      }
      setSelected(new Set()); if (ids.includes(open)) setOpen('');
      if (failed.length) throw new Error(`Could not delete ${failed.join('; ')}`);
    }, ids.length === 1 ? `Deleted ${names[0]}.` : `Deleted ${ids.length} ${kind.label.toLowerCase()}.`);
  }

  async function rename(event: FormEvent) {
    event.preventDefault();
    if (!renaming?.value.trim()) return;
    const target = renaming;
    if (await run(() => api(`${kind.detail}/${target.id}`, { method: 'PATCH', body: JSON.stringify({ name: target.value.trim() }) }), `Renamed to ${target.value.trim()}.`)) setRenaming(null);
  }

  const columns = 4 + kind.columns.length;
  return <>
    {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
    {notice && <p className="fineprint ok" role="status">{notice}</p>}
    <div className="object-kinds" role="tablist" aria-label="Object types">
      {KINDS.map(entry => <button key={entry.key} type="button" role="tab" aria-selected={entry.key === kind.key} className={entry.key === kind.key ? 'active' : ''} onClick={() => choose(entry.key)}>
        {entry.label}<span className="count">{counted(lists[entry.key])}</span></button>)}
    </div>
    <Panel title={kind.label} subtitle={`${counted(lists[kind.key])} saved · private to you`} actions={<Link className="text-link" href={kind.create}>Create {singular(kind)} →</Link>}>
      <div className="object-toolbar">
        <input type="search" aria-label={`Search ${kind.label.toLowerCase()}`} placeholder="Search by name, symbol or id" value={query} onChange={event => setQuery(event.target.value)} />
        <button type="button" className="secondary danger" disabled={busy || !selected.size} onClick={() => void remove([...selected])}>Delete selected{selected.size ? ` (${selected.size})` : ''}</button>
      </div>
      <div className="table-scroll"><table className="users-table objects-table" aria-label={kind.label}>
        <thead><tr>
          <th><input type="checkbox" aria-label={`Select all ${kind.label.toLowerCase()}`} checked={allShown} disabled={!shown.length}
            onChange={() => setSelected(allShown ? new Set() : new Set(shown.map(item => item.id)))} /></th>
          <th>Name</th>{kind.columns.map(column => <th key={column.label}>{column.label}</th>)}<th>ID</th><th />
        </tr></thead>
        <tbody>{shown.map(item => {
          const name = nameOf(kind, item);
          return <Fragment key={item.id}>
            <tr className={open === item.id ? 'open' : ''}>
              <td><input type="checkbox" aria-label={`Select ${name}`} checked={selected.has(item.id)} onChange={() => toggle(item.id)} /></td>
              <td className="text">{renaming?.id === item.id
                ? <form className="inline-form" onSubmit={rename}>
                    <input aria-label={`New name for ${name}`} autoFocus maxLength={80} value={renaming.value} onChange={event => setRenaming({ id: item.id, value: event.target.value })}
                      onKeyDown={event => { if (event.key === 'Escape') setRenaming(null); }} />
                    <button className="secondary" type="submit" disabled={busy || !renaming.value.trim()}>Save</button>
                    <button className="text-button" type="button" onClick={() => setRenaming(null)}>Cancel</button>
                  </form>
                : <strong>{name}</strong>}</td>
              {kind.columns.map(column => <td key={column.label}>{column.value(item) ?? '—'}</td>)}
              <td><button type="button" className="text-button mono" title={`Copy ${item.id}`} onClick={() => { void navigator.clipboard?.writeText(item.id); setNotice(`Copied ${item.id}.`); }}>{item.id.slice(0, 8)}</button></td>
              <td><div className="button-row">
                {kind.rename && <button type="button" className="text-button" disabled={busy} onClick={() => setRenaming({ id: item.id, value: String(item.name || '') || name })}>Rename</button>}
                {kind.editor && <button type="button" className="text-button" disabled={busy} aria-expanded={open === item.id} onClick={() => setOpen(open === item.id ? '' : item.id)}>{open === item.id ? 'Close' : 'Edit'}</button>}
                <button type="button" className="text-button danger" disabled={busy} onClick={() => void remove([item.id])}>Delete</button>
              </div></td>
            </tr>
            {open === item.id && kind.editor && <tr className="object-detail"><td colSpan={columns + 1}>
              {kind.editor === 'strategy' ? <StrategyEditor kind={kind} item={item} run={run} /> : <BookEditor kind={kind} id={item.id} run={run} />}
            </td></tr>}
          </Fragment>;
        })}</tbody>
      </table></div>
      {!shown.length && <p className="empty-small">{lists[kind.key] === undefined ? 'Loading…' : query ? 'Nothing matches.' : `No saved ${kind.label.toLowerCase()} yet.`}</p>}
      {kind.note && <p className="fineprint object-note">{kind.note}</p>}
    </Panel>
  </>;
}

type Run = (work: () => Promise<unknown>, done: string) => Promise<boolean>;

function StrategyEditor({ kind, item, run }: { kind: Kind; item: Item; run: Run }) {
  const [text, setText] = useState(() => JSON.stringify(item.definition ?? {}, null, 2));
  const [invalid, setInvalid] = useState('');
  function save(event: FormEvent) {
    event.preventDefault();
    let definition: unknown;
    try { definition = JSON.parse(text); setInvalid(''); } catch (failure) { setInvalid(`Not valid JSON: ${errorMessage(failure)}`); return; }
    void run(() => api(`${kind.detail}/${item.id}`, { method: 'PATCH', body: JSON.stringify({ name: item.name, definition, revision: item.revision }) }), `Saved ${item.name} (revision ${item.revision + 1}).`);
  }
  return <form className="form-body object-editor" onSubmit={save}>
    <label>Strategy definition (JSON)<textarea rows={12} spellCheck={false} value={text} onChange={event => setText(event.target.value)} /></label>
    {invalid && <p className="fineprint bad" role="alert">{invalid}</p>}
    <div className="button-row"><button className="primary" type="submit">Save definition</button><Link className="text-link" href="/strategies">Open the strategy builder →</Link></div>
  </form>;
}

const INSTRUMENT_FIELDS = ['symbol', 'kind', 'underlying', 'right', 'expiry', 'strike', 'multiplier'];
const ORDER_FIELDS = ['side', 'type', 'quantity', 'limit_price'];

function BookEditor({ kind, id, run }: { kind: Kind; id: string; run: Run }) {
  const [book, setBook] = useState<Item | null>(null);
  const [cash, setCash] = useState('');
  const [failed, setFailed] = useState('');
  const load = useCallback(async () => {
    try { const found = await api<Item>(`${kind.detail}/${id}`); setBook(found); setCash(String(found.initial_cash ?? found.cash ?? '')); }
    catch (failure) { setFailed(errorMessage(failure)); }
  }, [kind, id]);
  useEffect(() => { void load(); }, [load]);
  if (failed) return <p className="fineprint bad">{failed}</p>;
  if (!book) return <p className="fineprint">Loading…</p>;
  const pending = (book.orders as Item[]).filter(order => order.status === 'pending');
  const after = (work: () => Promise<unknown>) => async () => { try { await work(); } finally { await load(); } };
  const removeAll = (component: 'instruments' | 'orders', rows: Item[], label: (row: Item) => string) => run(after(async () => {
    const failed: string[] = [];
    for (const row of rows) {
      try { await api(`${kind.detail}/${id}/${component}/${row.id}`, { method: 'DELETE' }); }
      catch (failure) { failed.push(`${label(row)}: ${errorMessage(failure)}`); }
    }
    if (failed.length) throw new Error(`Could not delete ${failed.join('; ')}`);
  }), `Deleted ${rows.length} ${component === 'orders' ? 'order' : 'instrument'}${rows.length === 1 ? '' : 's'}.`);
  const orderLabel = (row: Item) => `${row.side} ${row.symbol ?? row.instrument_id?.slice(0, 8)}`;

  return <div className="form-body object-editor">
    <form className="inline-form" onSubmit={event => { event.preventDefault(); void run(after(() => api(`${kind.detail}/${id}`, { method: 'PATCH', body: JSON.stringify({ cash: Number(cash) }) })), `Starting cash set to ${cash}.`); }}>
      <label>Starting cash ({book.currency})<input aria-label="Starting cash" inputMode="decimal" value={cash} onChange={event => setCash(event.target.value)} /></label>
      <button className="secondary" type="submit" disabled={!cash.trim() || cash === String(book.initial_cash)}>Save cash</button>
    </form>
    <ComponentTable title="Instruments" rows={book.instruments} fields={INSTRUMENT_FIELDS} empty="No instruments."
      save={(row, change) => run(after(() => api(`${kind.detail}/${id}/instruments/${row.id}`, { method: 'PATCH', body: JSON.stringify(change) })), `Updated ${row.symbol}.`)}
      remove={rows => removeAll('instruments', rows, row => String(row.symbol))} />
    <ComponentTable title="Pending orders" rows={pending} fields={ORDER_FIELDS} empty="No pending orders." label={orderLabel}
      save={(row, change) => run(after(() => api(`${kind.detail}/${id}/orders/${row.id}`, { method: 'PATCH', body: JSON.stringify(change) })), 'Order updated.')}
      remove={rows => removeAll('orders', rows, orderLabel)} />
  </div>;
}

function ComponentTable({ title, rows, fields, empty, label = row => String(row.symbol), save, remove }: {
  title: string; rows: Item[]; fields: string[]; empty: string; label?: (row: Item) => string;
  save: (row: Item, change: Record<string, unknown>) => Promise<boolean>; remove: (rows: Item[]) => Promise<boolean>;
}) {
  const [editing, setEditing] = useState<{ id: string; values: Record<string, string> } | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const chosen = rows.filter(row => picked.has(row.id));
  const all = rows.length > 0 && chosen.length === rows.length;
  function drop(targets: Item[]) {
    if (!confirm(targets.length === 1 ? `Delete ${label(targets[0])}?` : `Delete ${targets.length} ${title.toLowerCase()}?`)) return;
    void remove(targets).then(() => setPicked(new Set()));
  }
  const used = fields.filter(field => rows.some(row => row[field] !== undefined && row[field] !== null));
  function commit(row: Item) {
    if (!editing) return;
    const change = Object.fromEntries(used.filter(field => editing.values[field] !== String(row[field] ?? ''))
      .map(field => [field, typeof row[field] === 'number' ? Number(editing.values[field]) : editing.values[field]]));
    if (!Object.keys(change).length) { setEditing(null); return; }
    void save(row, change).then(ok => { if (ok) setEditing(null); });
  }
  return <section aria-label={title}>
    <div className="object-subhead"><h3>{title}</h3>
      {rows.length > 0 && <button type="button" className="text-button danger" disabled={!chosen.length} onClick={() => drop(chosen)}>Delete selected{chosen.length ? ` (${chosen.length})` : ''}</button>}</div>
    {!rows.length ? <p className="fineprint">{empty}</p> : <div className="table-scroll"><table className="users-table compact-table" aria-label={title}>
      <thead><tr><th><input type="checkbox" aria-label={`Select all ${title.toLowerCase()}`} checked={all} onChange={() => setPicked(all ? new Set() : new Set(rows.map(row => row.id)))} /></th>{used.map(field => <th key={field}>{field.replace('_', ' ')}</th>)}<th /></tr></thead>
      <tbody>{rows.map(row => <tr key={row.id}>
        <td><input type="checkbox" aria-label={`Select ${label(row)}`} checked={picked.has(row.id)}
          onChange={() => setPicked(current => { const next = new Set(current); if (next.has(row.id)) next.delete(row.id); else next.add(row.id); return next; })} /></td>
        {used.map(field => <td key={field}>{editing?.id === row.id
          ? <input aria-label={`${label(row)} ${field.replace('_', ' ')}`} value={editing.values[field] ?? ''} onChange={event => setEditing({ id: row.id, values: { ...editing.values, [field]: event.target.value } })} />
          : String(row[field] ?? '—')}</td>)}
        <td><div className="button-row">{editing?.id === row.id
          ? <><button type="button" className="secondary" onClick={() => commit(row)}>Save</button><button type="button" className="text-button" onClick={() => setEditing(null)}>Cancel</button></>
          : <><button type="button" className="text-button" aria-label={`Edit ${label(row)}`} onClick={() => setEditing({ id: row.id, values: Object.fromEntries(used.map(field => [field, String(row[field] ?? '')])) })}>Edit</button>
             <button type="button" className="text-button danger" aria-label={`Delete ${label(row)}`} onClick={() => drop([row])}>Delete</button></>}
        </div></td>
      </tr>)}</tbody>
    </table></div>}
  </section>;
}
