"use client";

import { ChangeEvent, DragEvent, FormEvent, useCallback, useEffect, useMemo, useState } from 'react';
import { currency } from '../lib/balance';
import { errorMessage } from '../lib/format';
import {
  ledger, ledgerPath, signed, sortProposals, SOURCE_LABELS,
  type Cashflow, type Category, type LedgerDocument, type Proposal, type Rule, type Transaction, type UploadResult,
} from '../lib/ledger';
import { ColumnChart } from './research/charts';
import { ErrorBanner } from './ui/feedback';
import { Panel } from './ui/panel';

const CONFIDENCE_HINT = { high: 'Read directly from the file', medium: 'Inferred from patterns: check it', low: 'Needs your input or is a rough estimate' };

/** Statement and transaction import for a balance sheet, backed by the ledger microservice. Parsing is rule-based; files never leave this machine. */
export function LedgerPanel({ sheetId, code, onApplied }: { sheetId: string; code: string; onApplied: () => Promise<void> }) {
  const [categories, setCategories] = useState<Category[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [documents, setDocuments] = useState<LedgerDocument[]>([]);
  const [summary, setSummary] = useState<Cashflow | null>(null);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [uploads, setUploads] = useState<UploadResult[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState({ account: '', category: '', q: '' });
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [down, setDown] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [rule, setRule] = useState({ pattern: '', category: 'groceries' });
  const [modelReads, setModelReads] = useState(false);  // the optional local-model fallback for hard PDFs

  const labels = useMemo(() => Object.fromEntries(categories.map(c => [c.key, c.label])), [categories]);
  const accounts = useMemo(() => Object.fromEntries((summary?.accounts ?? []).map(a => [a.id, a.name])), [summary]);

  const loadTransactions = useCallback(async () => {
    const query = new URLSearchParams({ limit: '300', ...Object.fromEntries(Object.entries(filter).filter(([, v]) => v)) });
    setTransactions((await ledger<{ transactions: Transaction[] }>(`${ledgerPath(sheetId, '/transactions')}?${query}`)).transactions);
  }, [sheetId, filter]);

  const load = useCallback(async () => {
    try {
      const [found, docs, flow, kept] = await Promise.all([
        ledger<{ proposals: Proposal[] }>(ledgerPath(sheetId, '/proposals')), ledger<{ documents: LedgerDocument[] }>(ledgerPath(sheetId, '/documents')),
        ledger<Cashflow>(ledgerPath(sheetId, '/summary')), ledger<{ rules: Rule[] }>(ledgerPath(sheetId, '/rules'))]);
      setProposals(sortProposals(found.proposals)); setDocuments(docs.documents); setSummary(flow); setRules(kept.rules); setDown(false);
      setSelected(new Set(found.proposals.filter(p => p.confidence === 'high' && !p.needs.length).map(p => p.id)));
    } catch (failure) {
      const message = errorMessage(failure, 'The ledger service is unavailable.');
      if (/not running|unreachable/i.test(message)) setDown(true); else setError(message);
    }
  }, [sheetId]);

  useEffect(() => { ledger<{ categories: Category[]; llm?: boolean }>('/api/ledger/v1/ledger/catalog').then(found => { setCategories(found.categories); setModelReads(!!found.llm); }).catch(() => setDown(true)); }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { if (!down) void loadTransactions().catch(() => undefined); }, [loadTransactions, down, documents]);

  async function run(label: string, action: () => Promise<void>) {
    setBusy(label); setError('');
    try { await action(); } catch (failure) { setError(errorMessage(failure, 'The ledger request failed.')); } finally { setBusy(''); }
  }

  function upload(files: FileList | File[]) {
    const list = Array.from(files);
    if (!list.length) return;
    void run(`Reading ${list.length} file${list.length > 1 ? 's' : ''}…`, async () => {
      const form = new FormData();
      for (const file of list) form.append('files', file, file.name);
      const result = await ledger<{ results: UploadResult[] }>(ledgerPath(sheetId, '/documents'), { method: 'POST', body: form });
      setUploads(result.results);
      await load();
    });
  }

  function apply(ids: string[]) {
    void run('Applying…', async () => {
      const failures: string[] = [];
      for (const id of ids) {
        const proposal = proposals.find(p => p.id === id);
        const overrides = proposal?.needs.length ? Object.fromEntries(proposal.needs.map(field => [field, inputs[`${id}:${field}`] ?? ''])) : undefined;
        try { await ledger(ledgerPath(sheetId, `/proposals/${id}/apply`), { method: 'POST', body: JSON.stringify({ overrides }) }); }
        catch (failure) { failures.push(`${proposal?.title ?? id}: ${errorMessage(failure)}`); }
      }
      await Promise.all([load(), onApplied()]);
      if (failures.length) throw new Error(failures.join(' · '));
    });
  }

  const ready = proposals.filter(p => selected.has(p.id));
  const blocked = ready.filter(p => p.needs.some(field => !(inputs[`${p.id}:${field}`] ?? '').trim()));

  if (down) return <Panel title="Import statements" subtitle="The ledger service is not running">
    <div className="ledger-down"><p>Statement import runs in a separate local service so your files stay on this machine. Start it, then reload:</p>
      <pre>.venv/bin/python -m services.ledger</pre><button type="button" className="secondary" onClick={() => { setDown(false); void load(); }}>Try again</button></div>
  </Panel>;

  return <div className="ledger">
    {error && <ErrorBanner title="Import problem" onDismiss={() => setError('')}>{error}</ErrorBanner>}
    <Panel title="Import statements and exports" subtitle="Bank and credit card statements, transaction exports, P&L reports and brokerage positions: CSV, Excel (.xlsx), PDF or OFX/QFX">
      <label className={`dropzone ${dragging ? 'over' : ''}`} onDragOver={(event: DragEvent) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)}
        onDrop={(event: DragEvent) => { event.preventDefault(); setDragging(false); upload(event.dataTransfer.files); }}>
        <input type="file" multiple accept=".csv,.tsv,.txt,.xlsx,.xlsm,.pdf,.ofx,.qfx" aria-label="Statement files" disabled={!!busy}
          onChange={(event: ChangeEvent<HTMLInputElement>) => { if (event.target.files) upload(event.target.files); event.target.value = ''; }} />
        <strong>{busy.startsWith('Reading') ? busy : 'Drop files here or choose files'}</strong>
        <small>Read on this machine by rules{modelReads ? ', with a local model as a fallback for PDFs the rules cannot read' : ', never by an AI model'}. Files are discarded after reading; only the transactions and figures are kept.</small>
      </label>
      {uploads.length > 0 && <ul className="upload-results" role="status">{uploads.map(result => <li key={result.filename} className={result.ok ? 'ok' : 'bad'}>
        <strong>{result.filename}</strong>
        {result.ok ? <span>{result.document!.parts.map(part => part.kind === 'transactions' ? `${part.account}: ${part.added} new transactions${part.duplicates ? ` (${part.duplicates} already imported)` : ''}`
          : part.kind === 'holdings' ? `${part.account}: ${part.positions} positions` : 'P&L report').join(' · ')} · {result.proposals!.length} suggestion{result.proposals!.length === 1 ? '' : 's'}</span>
          : <span>{result.error}</span>}
        {result.ok && result.document!.parts.flatMap(part => part.notes).map(note => <small key={note}>{note}</small>)}
      </li>)}</ul>}
    </Panel>

    <Panel title="Suggested balance sheet changes" subtitle={proposals.length ? `${proposals.length} to review. Nothing changes until you apply it.` : 'Import a file to get suggestions'}
      actions={proposals.length ? <div className="button-row">
        <button type="button" className="primary" disabled={!!busy || !ready.length || blocked.length > 0} onClick={() => apply(ready.map(p => p.id))}
          title={blocked.length ? 'Fill in the highlighted values first' : undefined}>{busy === 'Applying…' ? busy : `Apply ${ready.length} selected`}</button>
      </div> : undefined}>
      {proposals.length ? <ul className="proposal-list">{proposals.map(proposal => <li key={proposal.id} className={`proposal ${proposal.confidence}`}>
        <input type="checkbox" aria-label={`Select ${proposal.title}`} checked={selected.has(proposal.id)} onChange={event => setSelected(current => {
          const next = new Set(current); if (event.target.checked) next.add(proposal.id); else next.delete(proposal.id); return next; })} />
        <div>
          <strong>{proposal.update ? 'Update · ' : proposal.kind === 'sheet' ? 'Sheet · ' : 'Add · '}{proposal.title}</strong>
          <small>{proposal.detail} · from {proposal.filename}</small>
          {proposal.needs.map(field => <label key={field} className="needs">{field === 'value' ? (proposal.payload.kind === 'liability' ? 'Balance owed' : 'Value') : field}
            <input type="number" min="0" step="any" inputMode="decimal" aria-label={`${field} for ${proposal.title}`} value={inputs[`${proposal.id}:${field}`] ?? ''}
              onChange={event => setInputs(current => ({ ...current, [`${proposal.id}:${field}`]: event.target.value }))} /></label>)}
        </div>
        <span className={`confidence ${proposal.confidence}`} title={CONFIDENCE_HINT[proposal.confidence]}>{proposal.confidence}</span>
        <button type="button" className="text-button" disabled={!!busy} onClick={() => void run('Dismissing…', async () => {
          await ledger(ledgerPath(sheetId, `/proposals/${proposal.id}/dismiss`), { method: 'POST' }); await load(); })}>Dismiss</button>
      </li>)}</ul> : <p className="empty-small">No suggestions waiting.</p>}
    </Panel>

    {summary && summary.monthly.length > 0 && <div className="two-column">
      <Panel title="Cash flow" subtitle={`${summary.range?.start} to ${summary.range?.end} · transfers and card payments excluded`}>
        <div className="metrics-grid compact">
          <div className="kpi"><span>Income / month</span><strong>{currency(summary.average_income, code)}</strong></div>
          <div className="kpi"><span>Spending / month</span><strong>{currency(summary.average_expenses, code)}</strong></div>
          <div className="kpi"><span>Savings rate</span><strong className={summary.savings_rate !== null && summary.savings_rate < 0 ? 'negative' : ''}>{summary.savings_rate === null ? '—' : `${Math.round(summary.savings_rate * 100)}%`}</strong></div>
        </div>
        <ColumnChart title="Monthly income and spending" categories={summary.monthly.map(row => `${row.month}${row.complete ? '' : '*'}`)} series={[
          { label: 'Income', values: summary.monthly.map(row => Number(row.income)), tone: 'up' }, { label: 'Spending', values: summary.monthly.map(row => Number(row.expenses)), tone: 'down' }]} />
        <p className="fineprint">* partial month, left out of the averages.</p>
      </Panel>
      <Panel title="Where it goes" subtitle="Average per month">
        <ul className="ratio-list">{summary.by_category.filter(row => row.flow === 'expense').slice(0, 12).map(row => <li key={row.category}><span>{row.label}<small>{row.flow}</small></span><strong>{currency(row.monthly, code)}</strong></li>)}</ul>
      </Panel>
    </div>}

    <Panel title="Transactions" subtitle={`${transactions.length} shown · change a category to fix it; tick “always” to make a rule`}>
      <form className="ledger-filters" onSubmit={(event: FormEvent) => { event.preventDefault(); void loadTransactions(); }}>
        <select aria-label="Account" value={filter.account} onChange={event => setFilter({ ...filter, account: event.target.value })}><option value="">All accounts</option>
          {(summary?.accounts ?? []).map(account => <option key={account.id} value={account.id}>{account.name}</option>)}</select>
        <select aria-label="Category filter" value={filter.category} onChange={event => setFilter({ ...filter, category: event.target.value })}><option value="">All categories</option>
          {categories.map(c => <option key={c.key} value={c.key}>{c.label}</option>)}</select>
        <input aria-label="Search transactions" placeholder="Search descriptions" value={filter.q} maxLength={80} onChange={event => setFilter({ ...filter, q: event.target.value })} />
      </form>
      <div className="table-scroll ledger-table"><table><thead><tr><th>Date</th><th>Description</th><th>Account</th><th>Amount</th><th>Category</th></tr></thead>
        <tbody>{transactions.map(row => <tr key={row.id} className={row.flow}>
          <td>{row.date}</td><td title={row.memo ?? undefined}>{row.description}</td><td>{accounts[row.account_id] ?? ''}</td>
          <td className={Number(row.amount) < 0 ? 'negative' : 'positive'}>{signed(row.amount)}</td>
          <td><CategoryPicker row={row} categories={categories} disabled={!!busy} onChange={(category, remember) => void run('Saving…', async () => {
            await ledger(ledgerPath(sheetId, `/transactions/${row.id}`), { method: 'PATCH', body: JSON.stringify({ category, remember }) });
            await Promise.all([loadTransactions(), load()]);
          })} /><small className="source">{SOURCE_LABELS[row.category_source]}</small></td>
        </tr>)}</tbody></table></div>
      {!transactions.length && <p className="empty-small">No transactions yet.</p>}
    </Panel>

    <div className="two-column">
      <Panel title="Imported files" subtitle="Removing a file removes its transactions">
        {documents.length ? <ul className="plain-list ledger-docs">{documents.map(doc => <li key={doc.id}>
          <span><strong>{doc.filename}</strong><small>{doc.uploaded_at.slice(0, 10)} · {doc.parts.map(part => part.account || part.kind).join(', ')}</small></span>
          <button type="button" className="text-button danger" disabled={!!busy} aria-label={`Remove ${doc.filename}`} onClick={() => void run('Removing…', async () => {
            await ledger(ledgerPath(sheetId, `/documents/${doc.id}`), { method: 'DELETE' }); await load(); })}>Remove</button>
        </li>)}</ul> : <p className="empty-small">Nothing imported yet.</p>}
      </Panel>
      <Panel title="Your category rules" subtitle="Description contains → category. Your rules beat the built-in ones.">
        <form className="ledger-rule" onSubmit={(event: FormEvent) => { event.preventDefault(); void run('Saving…', async () => {
          await ledger(ledgerPath(sheetId, '/rules'), { method: 'POST', body: JSON.stringify(rule) }); setRule({ ...rule, pattern: '' }); await Promise.all([load(), loadTransactions()]); }); }}>
          <input aria-label="Description contains" placeholder="e.g. COSTCO" required minLength={2} maxLength={80} value={rule.pattern} onChange={event => setRule({ ...rule, pattern: event.target.value })} />
          <select aria-label="Rule category" value={rule.category} onChange={event => setRule({ ...rule, category: event.target.value })}>{categories.map(c => <option key={c.key} value={c.key}>{c.label}</option>)}</select>
          <button type="submit" className="secondary" disabled={!!busy}>Add rule</button>
        </form>
        <ul className="plain-list">{rules.map(item => <li key={item.id}><span><code>{item.pattern}</code> → {labels[item.category] ?? item.category}</span>
          <button type="button" className="text-button danger" onClick={() => void run('Removing…', async () => { await ledger(ledgerPath(sheetId, `/rules/${item.id}`), { method: 'DELETE' }); await load(); })}>Remove</button></li>)}</ul>
      </Panel>
    </div>
  </div>;
}

function CategoryPicker({ row, categories, disabled, onChange }: { row: Transaction; categories: Category[]; disabled: boolean; onChange: (category: string, remember: boolean) => void }) {
  const [remember, setRemember] = useState(false);
  return <span className="category-picker">
    <select aria-label={`Category for ${row.description}`} value={row.category} disabled={disabled} onChange={event => onChange(event.target.value, remember)}>
      {categories.map(c => <option key={c.key} value={c.key}>{c.label}</option>)}</select>
    <label title="Also apply to future transactions with this description"><input type="checkbox" checked={remember} onChange={event => setRemember(event.target.checked)} />always</label>
  </span>;
}
