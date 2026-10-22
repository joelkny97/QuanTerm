"use client";

import { KeyboardEvent, useEffect, useState } from 'react';
import { addSymbols, parseSymbols, type FeedKey } from '../lib/bulk';

const KEY = 'quanterm.data.symbols';
const MAX_SAVED = 30;

function readSaved(): string[] {
  try { const found = JSON.parse(localStorage.getItem(KEY) || '[]'); return Array.isArray(found) ? found.filter(item => typeof item === 'string') : []; }
  catch { return []; }
}
function writeSaved(symbols: string[]) {
  try { localStorage.setItem(KEY, JSON.stringify(symbols.slice(-MAX_SAVED))); } catch { /* storage blocked: chips still work for this visit */ }
}

/** Multi-select symbol field for the single-symbol data pages: typed symbols stay as chips (saved in this browser and shared by every data page),
 *  the highlighted chip is the one the page loads, and the link beside it sends all chips to the bulk tab. */
export function SymbolField({ value, onChange, feed, disabled }: { value: string; onChange: (symbol: string) => void; feed: FeedKey; disabled?: boolean }) {
  const [saved, setSaved] = useState<string[]>([]);
  const [text, setText] = useState('');
  const [invalid, setInvalid] = useState('');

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
    if (symbol === value && next.length) onChange(next.at(-1)!);
  }

  const bulk = `/data/bulk?feed=${feed}${saved.length ? `&symbols=${encodeURIComponent(saved.join(','))}` : ''}`;
  return <div className="symbol-field">
    <div className="symbol-field-head"><span>Symbols</span><a className="text-link" href={bulk} title="Pull this feed for all of these symbols, or a whole index, sector or industry">Bulk download{saved.length > 1 ? ` (${saved.length})` : ''} →</a></div>
    <div className={`symbol-field-box ${disabled ? 'disabled' : ''}`}>
      <ul className="chips" aria-label="Saved symbols">{saved.map(symbol => <li key={symbol} className={`symbol-token ${symbol === value ? 'active' : ''}`}>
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
  </div>;
}
