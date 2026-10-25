"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import { currency, grouped, ratioViews, SOURCE_LABELS, type BalanceItem, type BalanceSheet, type Catalog, type ItemKind, type SheetSummary, type Snapshot, type Valuation } from '../lib/balance';
import { errorMessage } from '../lib/format';
import { SYMBOL_PATTERN } from '../lib/nav';
import { AllocationChart } from './allocation-chart';
import { LedgerPanel } from './ledger-panel';
import { HighchartsChart } from './highcharts-chart';
import { EmptyState, ErrorBanner, KpiTile } from './ui/feedback';
import { Panel } from './ui/panel';
import { ButtonTabs } from './ui/tabs';

const KINDS = [['asset', 'Asset'], ['liability', 'Liability']] as const;
const VIEWS = [['sheet', 'Balance sheet'], ['import', 'Import & transactions']] as const;
const VALUATIONS: [Valuation, string][] = [['manual', 'Enter a value'], ['holding', 'Shares or coins (market price)'], ['paper_book', 'A paper book']];
const BLANK = { name: '', category: '', valuation: 'manual' as Valuation, value: '', institution: '', symbol: '', quantity: '', cost_basis: '', book_id: '',
  interest_rate: '', monthly_payment: '', notes: '' };
type Draft = typeof BLANK;

// api() already sends the JSON content type; adding another header would duplicate it.
const json = (method: string, body?: object): RequestInit => ({ method, body: body ? JSON.stringify(body) : undefined });

/** Only the fields that apply to the kind and valuation, with empty optional fields left out. */
function payload(kind: ItemKind, draft: Draft): Record<string, string> {
  const fields = ['name', 'category', 'institution', 'notes', ...(kind === 'liability' ? ['value', 'interest_rate', 'monthly_payment'] : ['valuation',
    ...(draft.valuation === 'manual' ? ['value'] : draft.valuation === 'holding' ? ['symbol', 'quantity', 'cost_basis', 'value'] : ['book_id'])])];
  const out: Record<string, string> = { kind };
  for (const field of fields) if (draft[field as keyof Draft] !== '') out[field] = draft[field as keyof Draft];
  return out;
}

function ItemRow({ item, code, onEdit, onDelete, busy }: { item: BalanceItem; code: string; onEdit: () => void; onDelete: () => void; busy: boolean }) {
  const detail = item.valuation === 'holding' ? `${item.quantity} ${item.symbol}${item.price ? ` @ ${currency(item.price, code)}` : ''}`
    : item.valuation === 'paper_book' ? `Paper book${item.book_name ? `: ${item.book_name}` : ''}`
    : item.kind === 'liability' ? [item.interest_rate ? `${item.interest_rate}% APR` : '', item.monthly_payment ? `${currency(item.monthly_payment, code)}/mo` : ''].filter(Boolean).join(' · ')
    : item.institution ?? '';
  return <li className="balance-item">
    <div><strong>{item.name}</strong><small>{[detail, item.kind === 'asset' && item.institution && item.valuation !== 'manual' ? item.institution : ''].filter(Boolean).join(' · ')}</small></div>
    <span className={`subtle-badge source-${item.value_source}`} title={item.value_as_of ? `As of ${item.value_as_of}` : undefined}>{SOURCE_LABELS[item.value_source]}</span>
    <span className="balance-value">{currency(item.current_value, code)}{item.unrealized_gain ? <small className={Number(item.unrealized_gain) >= 0 ? 'positive' : 'negative'}>
      {Number(item.unrealized_gain) >= 0 ? '+' : ''}{currency(item.unrealized_gain, code)}</small> : null}</span>
    <span className="balance-actions">
      <button type="button" className="text-button" disabled={busy} onClick={onEdit} aria-label={`Edit ${item.name}`}>Edit</button>
      <button type="button" className="text-button danger" disabled={busy} onClick={onDelete} aria-label={`Delete ${item.name}`}>Delete</button>
    </span>
  </li>;
}

export function BalanceSheetPage() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [sheets, setSheets] = useState<SheetSummary[]>([]);
  const [sheet, setSheet] = useState<BalanceSheet | null>(null);
  const [history, setHistory] = useState<Snapshot[]>([]);
  const [books, setBooks] = useState<{ id: string; name: string }[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [newName, setNewName] = useState('Household');
  const [newCurrency, setNewCurrency] = useState('USD');
  const [income, setIncome] = useState('');
  const [expenses, setExpenses] = useState('');
  const [kind, setKind] = useState<ItemKind>('asset');
  const [draft, setDraft] = useState<Draft>(BLANK);
  const [editing, setEditing] = useState<string | null>(null);
  const [view, setView] = useState<'sheet' | 'import'>('sheet');

  const labels = useMemo(() => Object.fromEntries([...(catalog?.assets ?? []), ...(catalog?.liabilities ?? [])].map(c => [c.key, c.label])), [catalog]);
  const categories = kind === 'asset' ? catalog?.assets ?? [] : catalog?.liabilities ?? [];

  const show = useCallback(async (id: string) => {
    const [found, points] = await Promise.all([api<BalanceSheet>(`v1/balance-sheets/${id}`), api<{ history: Snapshot[] }>(`v1/balance-sheets/${id}/snapshots`)]);
    setSheet(found); setHistory(points.history);
    setIncome(found.monthly_income ?? ''); setExpenses(found.monthly_expenses ?? '');
  }, []);
  const refreshList = useCallback(async () => setSheets((await api<{ sheets: SheetSummary[] }>('v1/balance-sheets')).sheets), []);

  useEffect(() => {
    void (async () => {
      try {
        const [found, list] = await Promise.all([api<Catalog>('v1/balance-sheets/catalog'), api<{ sheets: SheetSummary[] }>('v1/balance-sheets')]);
        setCatalog(found); setSheets(list.sheets);
        if (list.sheets[0]) await show(list.sheets[0].id);
      } catch (failure) { setError(errorMessage(failure, 'Unable to load balance sheets.')); }
    })();
    api<{ books: { id: string; name: string }[] }>('v1/portfolio-books').then(found => setBooks(found.books)).catch(() => setBooks([]));
  }, [show]);
  useEffect(() => { setDraft(current => ({ ...current, category: categories.some(c => c.key === current.category) ? current.category : categories[0]?.key ?? '' })); }, [kind, catalog]); // eslint-disable-line react-hooks/exhaustive-deps

  async function run(action: () => Promise<BalanceSheet | void>) {
    setBusy(true); setError('');
    try {
      const result = await action();
      if (result) { setSheet(result); setHistory((await api<{ history: Snapshot[] }>(`v1/balance-sheets/${result.id}/snapshots`)).history); }
      await refreshList();
    } catch (failure) { setError(errorMessage(failure, 'The balance sheet could not be updated.')); }
    finally { setBusy(false); }
  }

  function startEdit(item: BalanceItem) {
    setKind(item.kind); setEditing(item.id);
    setDraft({ name: item.name, category: item.category, valuation: item.valuation, value: item.value ?? '', institution: item.institution ?? '', symbol: item.symbol ?? '',
      quantity: item.quantity ?? '', cost_basis: item.cost_basis ?? '', book_id: item.book_id ?? '', interest_rate: item.interest_rate ?? '',
      monthly_payment: item.monthly_payment ?? '', notes: item.notes ?? '' });
  }
  function resetDraft() { setEditing(null); setDraft({ ...BLANK, category: categories[0]?.key ?? '' }); }

  function submitItem(event: FormEvent) {
    event.preventDefault();
    if (!sheet) return;
    const body = payload(kind, draft);
    void run(async () => {
      const result = editing ? await api<BalanceSheet>(`v1/balance-sheets/${sheet.id}/items/${editing}`, json('PATCH', { ...body, kind: undefined }))
        : await api<BalanceSheet>(`v1/balance-sheets/${sheet.id}/items`, json('POST', body));
      resetDraft();
      return result;
    });
  }

  const code = sheet?.currency ?? 'USD';
  const set = (field: keyof Draft) => (event: { target: { value: string } }) => setDraft(current => ({ ...current, [field]: event.target.value }));
  const assets = sheet && catalog ? grouped(sheet, 'asset', labels) : [];
  const liabilities = sheet && catalog ? grouped(sheet, 'liability', labels) : [];
  const netWorth = sheet ? Number(sheet.totals.net_worth) : 0;

  return <div className="data-layout">
    <Panel className="data-config" title="Balance sheets" subtitle="Your assets and liabilities, net worth and the ratios that matter. Stored only in this QuanTerm database.">
      <div className="form-body">
        {sheets.length > 0 && <label>Sheet<select aria-label="Balance sheet" value={sheet?.id ?? ''} disabled={busy} onChange={event => void run(() => show(event.target.value))}>
          {sheets.map(item => <option key={item.id} value={item.id}>{item.name} · {currency(item.net_worth, item.currency)}</option>)}</select></label>}
        {sheet && <form className="balance-settings" onSubmit={event => { event.preventDefault(); void run(() => api<BalanceSheet>(`v1/balance-sheets/${sheet.id}`, json('PATCH', { monthly_income: income || null, monthly_expenses: expenses || null }))); }}>
          <label>Monthly take-home income<input type="number" min="0" step="any" inputMode="decimal" value={income} onChange={event => setIncome(event.target.value)} /></label>
          <label>Monthly expenses<input type="number" min="0" step="any" inputMode="decimal" value={expenses} onChange={event => setExpenses(event.target.value)} /></label>
          <button type="submit" className="secondary" disabled={busy}>Save income & expenses</button>
          <p className="fineprint">Used for the emergency-fund, savings-rate and debt-to-income ratios.</p>
        </form>}
        {sheet && <div className="button-row">
          <button type="button" className="text-button" disabled={busy} onClick={() => void run(() => api<BalanceSheet>(`v1/balance-sheets/${sheet.id}/snapshots`, json('POST')))}>Record today’s snapshot</button>
          <button type="button" className="text-button danger" disabled={busy} onClick={() => {
            if (!window.confirm(`Delete “${sheet.name}” and its history? This cannot be undone.`)) return;
            void run(async () => { await api(`v1/balance-sheets/${sheet.id}`, json('DELETE')); await fetch(`/api/ledger/v1/ledger/sheets/${sheet.id}`, { method: 'DELETE' }).catch(() => undefined); setSheet(null); setHistory([]); const list = (await api<{ sheets: SheetSummary[] }>('v1/balance-sheets')).sheets; setSheets(list); if (list[0]) await show(list[0].id); });
          }}>Delete sheet</button>
        </div>}
      </div>
      <form className="form-body new-sheet" onSubmit={event => { event.preventDefault(); void run(() => api<BalanceSheet>('v1/balance-sheets', json('POST', { name: newName, currency: newCurrency }))); }}>
        <span className="section-label">New sheet</span>
        <label>Name<input value={newName} maxLength={80} required onChange={event => setNewName(event.target.value)} /></label>
        <label>Currency<select aria-label="Currency" value={newCurrency} onChange={event => setNewCurrency(event.target.value)}>{(catalog?.currencies ?? ['USD']).map(c => <option key={c}>{c}</option>)}</select></label>
        <button type="submit" className="primary" disabled={busy || !newName.trim()}>Create sheet</button>
      </form>
    </Panel>
    <div className="results-column">
      {error && <ErrorBanner title="Balance sheet request failed">{error}</ErrorBanner>}
      {sheet ? <>
        <div className="metrics-grid">
          <KpiTile label="Net worth" value={currency(sheet.totals.net_worth, code)} tone={netWorth >= 0 ? '' : 'negative'} detail={`As of ${sheet.as_of.slice(0, 10)}`} />
          <KpiTile label="Assets" value={currency(sheet.totals.assets, code)} detail={`${currency(sheet.totals.liquid_assets, code)} liquid · ${currency(sheet.totals.invested_assets, code)} invested`} />
          <KpiTile label="Liabilities" value={currency(sheet.totals.liabilities, code)} detail={`${currency(sheet.totals.monthly_debt_payments, code)}/mo · ${currency(sheet.totals.annual_interest, code)} interest/yr`} />
          <KpiTile label="Emergency fund" value={sheet.ratios.emergency_fund_months === null ? '—' : `${sheet.ratios.emergency_fund_months} mo`} detail="Liquid assets ÷ monthly expenses" />
        </div>
        <ButtonTabs label="Balance sheet views" items={VIEWS} active={view} onSelect={setView} />
        {view === 'import' ? <LedgerPanel sheetId={sheet.id} code={code} onApplied={() => show(sheet.id)} /> : <>
        {sheet.notes.length > 0 && <ul className="balance-notes" role="status">{sheet.notes.map(note => <li key={note}>{note}</li>)}</ul>}
        <div className="two-column">
          <Panel title="Assets" subtitle={currency(sheet.totals.assets, code)}>
            {assets.length ? assets.map(group => <div key={group.category} className="balance-group"><h4>{group.label}<span>{currency(group.total, code)}</span></h4>
              <ul className="balance-list">{group.items.map(item => <ItemRow key={item.id} item={item} code={code} busy={busy} onEdit={() => startEdit(item)}
                onDelete={() => void run(() => api<BalanceSheet>(`v1/balance-sheets/${sheet.id}/items/${item.id}`, json('DELETE')))} />)}</ul></div>)
              : <p className="empty-small">No assets yet. Add accounts, holdings, property and other things you own.</p>}
          </Panel>
          <Panel title="Liabilities" subtitle={currency(sheet.totals.liabilities, code)}>
            {liabilities.length ? liabilities.map(group => <div key={group.category} className="balance-group"><h4>{group.label}<span>{currency(group.total, code)}</span></h4>
              <ul className="balance-list">{group.items.map(item => <ItemRow key={item.id} item={item} code={code} busy={busy} onEdit={() => startEdit(item)}
                onDelete={() => void run(() => api<BalanceSheet>(`v1/balance-sheets/${sheet.id}/items/${item.id}`, json('DELETE')))} />)}</ul></div>)
              : <p className="empty-small">No liabilities. Add mortgages, loans and card balances to see your real net worth.</p>}
          </Panel>
        </div>
        <Panel title={editing ? 'Edit item' : 'Add an item'} actions={!editing ? <ButtonTabs label="Item kind" items={KINDS} active={kind} onSelect={setKind} /> : undefined}>
          <form className="form-grid balance-form" onSubmit={submitItem}>
            <label>Name<input value={draft.name} maxLength={80} required placeholder={kind === 'asset' ? 'Checking account' : 'Mortgage'} onChange={set('name')} /></label>
            <label>Category<select aria-label="Category" value={draft.category} onChange={set('category')}>{categories.map(c => <option key={c.key} value={c.key}>{c.label}</option>)}</select></label>
            {kind === 'asset' && <label>Valued by<select aria-label="Valued by" value={draft.valuation} onChange={set('valuation')}>{VALUATIONS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>}
            {kind === 'asset' && draft.valuation === 'holding' ? <>
              <label>Symbol<input value={draft.symbol} pattern={SYMBOL_PATTERN} required placeholder="AAPL, BTC-USD" onChange={event => setDraft(current => ({ ...current, symbol: event.target.value.toUpperCase() }))} /></label>
              <label>Quantity<input type="number" min="0" step="any" required value={draft.quantity} onChange={set('quantity')} /></label>
              <label>Cost basis (optional)<input type="number" min="0" step="any" value={draft.cost_basis} onChange={set('cost_basis')} /></label>
              <label>Fallback value (optional)<input type="number" min="0" step="any" value={draft.value} onChange={set('value')} title="Used until a market quote is stored" /></label>
            </> : kind === 'asset' && draft.valuation === 'paper_book' ? <label>Paper book<select aria-label="Paper book" required value={draft.book_id} onChange={set('book_id')}>
              <option value="">Choose a book</option>{books.map(book => <option key={book.id} value={book.id}>{book.name}</option>)}</select></label>
              : <label>{kind === 'asset' ? 'Value' : 'Balance owed'}<input type="number" min="0" step="any" required value={draft.value} onChange={set('value')} /></label>}
            {kind === 'liability' && <>
              <label>Interest rate (APR %)<input type="number" min="0" max="100" step="any" value={draft.interest_rate} onChange={set('interest_rate')} /></label>
              <label>Monthly payment<input type="number" min="0" step="any" value={draft.monthly_payment} onChange={set('monthly_payment')} /></label>
            </>}
            <label>Institution (optional)<input value={draft.institution} maxLength={80} onChange={set('institution')} /></label>
            <div className="button-row">
              <button type="submit" className="primary" disabled={busy || !draft.category}>{editing ? 'Save changes' : `Add ${kind}`}</button>
              {editing && <button type="button" className="text-button" onClick={resetDraft}>Cancel</button>}
            </div>
          </form>
        </Panel>
        <div className="two-column">
          <Panel title="Ratios" subtitle="Common rules of thumb, not advice">
            <ul className="ratio-list">{ratioViews(sheet.ratios).map(view => <li key={view.key} title={view.hint}><span>{view.label}<small>{view.hint}</small></span>
              <strong className={view.tone}>{view.value}</strong></li>)}</ul>
          </Panel>
          <Panel title="Asset allocation">
            {sheet.allocation.length ? <AllocationChart title="Asset allocation" slices={sheet.allocation.map(row => ({ name: row.label, value: Number(row.value) }))} />
              : <p className="empty-small">Add assets to see how they are spread.</p>}
          </Panel>
        </div>
        <Panel title="Net worth over time" subtitle="One snapshot per day: every change records one, and “Record today’s snapshot” revalues market holdings">
          {history.length > 1 ? <HighchartsChart title="Net worth history" unit="price" labels={history.map(point => point.date)} series={[
            { label: 'Net worth', values: history.map(point => Number(point.net_worth)), color: 'series1' },
            { label: 'Assets', values: history.map(point => Number(point.assets)), color: 'up', dashed: true },
            { label: 'Liabilities', values: history.map(point => Number(point.liabilities)), color: 'down', dashed: true }]} />
            : <p className="empty-small">{history.length === 1 ? `First snapshot: ${currency(history[0].net_worth, code)} on ${history[0].date}. The chart starts with the second day.` : 'No snapshots yet.'}</p>}
        </Panel>
        </>}
      </> : !error && <EmptyState title="Know your net worth.">Create a balance sheet, then add what you own (cash, investments, retirement accounts, property) and what you owe. Stocks and crypto can be valued from market quotes, and paper books from their marks.</EmptyState>}
    </div>
  </div>;
}
