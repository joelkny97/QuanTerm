"use client";

import { KeyboardEvent, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { addSymbols, parseSymbols, type Basket, type BasketCatalog, type SicCode } from '../lib/bulk';
import { errorMessage } from '../lib/format';

const SHOWN = 80;

/** Multi-symbol selection (no <form> of its own, so it can sit inside one): type or paste tickers, add an index, sector, industry, SEC industry (SIC) or the watchlist, remove any of them. */
export function SymbolPicker({ value, onChange, onBasket, limit, disabled }: {
  value: string[]; onChange: (symbols: string[]) => void; onBasket?: (basket: Basket | null) => void; limit: number; disabled?: boolean;
}) {
  const [catalog, setCatalog] = useState<BasketCatalog | null>(null);
  const [text, setText] = useState('');
  const [invalid, setInvalid] = useState<string[]>([]);
  const [preset, setPreset] = useState('sp500');
  const [loaded, setLoaded] = useState<Basket | null>(null);
  const [sicQuery, setSicQuery] = useState('');
  const [sicCodes, setSicCodes] = useState<SicCode[]>([]);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState(false);

  useEffect(() => { api<BasketCatalog>('v1/data/baskets').then(setCatalog).catch(failure => setError(errorMessage(failure, 'Symbol lists are unavailable.'))); }, []);

  useEffect(() => {
    if (sicQuery.trim().length < 2) { setSicCodes([]); return; }
    const timer = setTimeout(() => {
      api<{ codes: SicCode[] }>(`v1/data/baskets/sic?q=${encodeURIComponent(sicQuery.trim())}`).then(found => setSicCodes(found.codes)).catch(() => setSicCodes([]));
    }, 300);
    return () => clearTimeout(timer);
  }, [sicQuery]);

  function add() {
    const parsed = parseSymbols(text);
    setInvalid(parsed.invalid);
    if (parsed.symbols.length) { onChange(addSymbols(value, parsed.symbols)); setText(''); }
  }

  async function load(key: string, mode: 'add' | 'replace') {
    setBusy(key); setError('');
    try {
      const basket = await api<Basket>(`v1/data/baskets/${key}`);
      setLoaded(basket);
      onChange(mode === 'replace' ? basket.symbols : addSymbols(value, basket.symbols));
      onBasket?.(mode === 'replace' ? basket : null);
    } catch (failure) {
      setError(errorMessage(failure, 'Unable to load that list.'));
    } finally { setBusy(''); }
  }

  const over = value.length > limit;
  const shown = expanded ? value : value.slice(0, SHOWN);
  return <div className="symbol-picker">
    <div className="picker-selection">
      <div className="symbol-field-head"><span>Symbols</span><span className="picker-count"><strong className={over ? 'bad' : ''}>{value.length} selected</strong>{over && <span className="bad"> · at most {limit} for this feed</span>}
        {value.length > 0 && <button type="button" className="text-button danger" disabled={disabled} onClick={() => { onChange([]); onBasket?.(null); setLoaded(null); }}>Clear all</button>}</span></div>
      <div className={`symbol-field-box ${disabled ? 'disabled' : ''}`}>
        {value.length > 0 && <ul className="chips" aria-label="Selected symbols">{shown.map(symbol => <li key={symbol} className="symbol-token">
          <span className="token-pick">{symbol}</span>
          <button type="button" className="token-remove" disabled={disabled} aria-label={`Remove ${symbol}`} onClick={() => { onChange(value.filter(item => item !== symbol)); onBasket?.(null); }}>×</button>
        </li>)}{value.length > SHOWN && <li><button type="button" className="text-button" onClick={() => setExpanded(!expanded)}>{expanded ? 'Show fewer' : `+${value.length - SHOWN} more`}</button></li>}</ul>}
        <input aria-label="Symbols to add" placeholder={value.length ? 'Add or paste…' : 'AAPL, MSFT, NVDA… or paste a list'} value={text} disabled={disabled} onChange={event => setText(event.target.value.toUpperCase())}
          onBlur={() => text.trim() && add()}
          onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
            if ((event.key === 'Enter' || event.key === ',') && text.trim()) { event.preventDefault(); add(); }
            else if (event.key === 'Enter') event.preventDefault();
            else if (event.key === 'Backspace' && !text && value.length) { onChange(value.slice(0, -1)); onBasket?.(null); }
          }}
          onPaste={event => { const pasted = event.clipboardData.getData('text'); if (/[\s,;]/.test(pasted.trim())) { event.preventDefault(); const parsed = parseSymbols(pasted); setInvalid(parsed.invalid); onChange(addSymbols(value, parsed.symbols)); } }} />
      </div>
    </div>
    {invalid.length > 0 && <p className="fineprint bad">Skipped {invalid.slice(0, 6).join(', ')}{invalid.length > 6 ? ` and ${invalid.length - 6} more` : ''}: not a ticker.</p>}

    <div className="picker-presets">
      <label>Index, sector or industry<select value={preset} disabled={disabled || !catalog} onChange={event => setPreset(event.target.value)}>
        {catalog?.groups.map(group => <optgroup key={group.name} label={group.name}>{group.baskets.map(item => <option key={item.key} value={item.key}>{item.label}{item.via ? ` (${item.via})` : ''}</option>)}</optgroup>)}
        {catalog && <optgroup label="Custom">{catalog.custom.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</optgroup>}
      </select></label>
      <div className="button-row">
        <button type="button" className="secondary" disabled={disabled || !!busy} onClick={() => void load(preset, 'replace')}>{busy === preset ? 'Loading…' : 'Use list'}</button>
        <button type="button" className="text-button" disabled={disabled || !!busy} onClick={() => void load(preset, 'add')}>Add to selection</button>
      </div>
    </div>
    <label>SEC industry (SIC)<input type="search" placeholder="semiconductor, 3674, banks…" value={sicQuery} disabled={disabled} onChange={event => setSicQuery(event.target.value)}
      onKeyDown={(event: KeyboardEvent) => { if (event.key === 'Enter') event.preventDefault(); }} /></label>
    {sicCodes.length > 0 && <ul className="sic-results" aria-label="SEC industries">{sicCodes.slice(0, 12).map(code => <li key={code.code}>
      <button type="button" className="text-button" disabled={disabled || !!busy} onClick={() => void load(`sic:${code.code}`, 'replace')}>{busy === `sic:${code.code}` ? 'Loading…' : `${code.code} · ${code.industry}`}</button>
    </li>)}</ul>}
    {loaded && <p className="fineprint">{loaded.label}: {loaded.symbols.length} symbols{loaded.as_of ? ` as of ${loaded.as_of}` : ''} · {loaded.source}{loaded.unmatched ? ` · ${loaded.unmatched} holdings without a listed ticker left out` : ''}</p>}
    {error && <p className="fineprint bad" role="alert">{error}</p>}
  </div>;
}
