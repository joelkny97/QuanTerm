"use client";

import { KeyboardEvent, useEffect, useState } from 'react';
import { addSymbols, parseSymbols, type FeedKey } from '../lib/bulk';
import { BulkDialog } from './bulk-dialog';

const KEY = 'quanterm.data.symbols';
const MAX_SAVED = 30;
// Feeds the bulk dialog offers from each page; the first is the page's own.
const RELATED: Partial<Record<FeedKey, FeedKey[]>> = { options_chain: ['options_chain', 'options_metrics'], quotes: ['quotes', 'history'] };

function readSaved(): string[] {
  try { const found = JSON.parse(localStorage.getItem(KEY) || '[]'); return Array.isArray(found) ? found.filter(item => typeof item === 'string') : []; }
  catch { return []; }
}
function writeSaved(symbols: string[]) {
  try { localStorage.setItem(KEY, JSON.stringify(symbols.slice(-MAX_SAVED))); } catch { /* storage blocked: chips still work for this visit */ }
}

/** Multi-select symbol field for the single-symbol data pages: typed symbols stay as chips (saved in this browser and shared by every data page),
 *  the highlighted chip is the one the page loads. Ticking two or more chips (or Select all) enables Bulk download, which pulls the page's feed for all of them. */
export function SymbolField({ value, onChange, feed, disabled }: { value: string; onChange: (symbol: string) => void; feed: FeedKey; disabled?: boolean }) {
  const [saved, setSaved] = useState<string[]>([]);
  const [text, setText] = useState('');
  const [invalid, setInvalid] = useState('');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulk, setBulk] = useState(false);

  useEffect(() => { setSaved(readSaved()); }, []);
  useEffect(() => {
    if (!value) return;
    setSaved(current => { if (current.includes(value)) return current; const next = addSymbols(current, [value]); writeSaved(next); return next; });
  }, [value]);

  function commit() {
    const parsed = parseSymbols(text);
    setInvalid(parsed.invalid.join(', '));
    if (!parsed.symbols.length) return;
    const next = addSymbols(saved, parsed.symbols);
    setSaved(next); writeSaved(next); setText('');
    onChange(parsed.symbols.at(-1)!);
  }

  function remove(symbol: string) {
    const next = saved.filter(item => item !== symbol);
    setSaved(next); writeSaved(next);
    setSelected(current => { const out = new Set(current); out.delete(symbol); return out; });
    if (symbol === value && next.length) onChange(next.at(-1)!);
  }

  const ticked = saved.filter(symbol => selected.has(symbol));
  const all = saved.length > 0 && ticked.length === saved.length;
  return <div className="symbol-field">
    <div className="symbol-field-head"><span>Symbols</span>
      <span className="button-row">
        {saved.length > 1 && <label className="check"><input type="checkbox" checked={all} disabled={disabled} onChange={() => setSelected(all ? new Set() : new Set(saved))} />Select all</label>}
        <button type="button" className="secondary bulk-open" disabled={disabled || ticked.length < 2} onClick={() => setBulk(true)}
          title={ticked.length < 2 ? 'Tick two or more symbols to download them together' : `Download this data for ${ticked.length} symbols`}>Bulk download{ticked.length > 1 ? ` (${ticked.length})` : ''}</button>
      </span>
    </div>
    <div className={`symbol-field-box ${disabled ? 'disabled' : ''}`}>
      <ul className="chips" aria-label="Saved symbols">{saved.map(symbol => <li key={symbol} className={`symbol-token ${symbol === value ? 'active' : ''} ${selected.has(symbol) ? 'ticked' : ''}`}>
        <input type="checkbox" aria-label={`Select ${symbol} for bulk download`} checked={selected.has(symbol)} disabled={disabled}
          onChange={() => setSelected(current => { const out = new Set(current); if (out.has(symbol)) out.delete(symbol); else out.add(symbol); return out; })} />
        <button type="button" className="token-pick" disabled={disabled} aria-pressed={symbol === value} onClick={() => onChange(symbol)}>{symbol}</button>
        <button type="button" className="token-remove" disabled={disabled} aria-label={`Remove ${symbol}`} onClick={() => remove(symbol)}>×</button>
      </li>)}</ul>
      <input aria-label="Add symbol" placeholder={saved.length ? 'Add…' : 'AAPL, MSFT…'} value={text} disabled={disabled} maxLength={200}
        onChange={event => setText(event.target.value.toUpperCase())} onBlur={() => text.trim() && commit()}
        onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
          if ((event.key === 'Enter' || event.key === ',') && text.trim()) { event.preventDefault(); commit(); }
          else if (event.key === 'Backspace' && !text && saved.length) remove(saved.at(-1)!);
        }} />
    </div>
    {invalid && <p className="fineprint bad">Not a ticker: {invalid}</p>}
    {bulk && <BulkDialog feeds={RELATED[feed] ?? [feed]} symbols={ticked} onClose={() => setBulk(false)} />}
  </div>;
}
