"use client";
import { useRouter } from 'next/navigation';
import { KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react';
import { suggest } from '../../lib/nav';
import { Icon } from './icons';

/** Bloomberg-style command line: `AAPL <GO>`, `BT MSFT`, `OPT SPY`, or a page name. */
export function CommandBar() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState('');
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const items = useMemo(() => open ? suggest(text) : [], [open, text]);

  useEffect(() => {
    function focus(event: globalThis.KeyboardEvent) {
      const target = event.target as HTMLElement;
      const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable;
      if ((event.key === 'k' && (event.metaKey || event.ctrlKey)) || (event.key === '/' && !typing)) {
        event.preventDefault();
        input.current?.focus();
        setOpen(true);
      }
    }
    window.addEventListener('keydown', focus);
    return () => window.removeEventListener('keydown', focus);
  }, []);

  function go(href: string) {
    setText(''); setOpen(false); setIndex(0);
    input.current?.blur();
    router.push(href);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown') { event.preventDefault(); setOpen(true); setIndex(value => Math.min(value + 1, Math.max(items.length - 1, 0))); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); setIndex(value => Math.max(value - 1, 0)); }
    else if (event.key === 'Enter' && items[index]) { event.preventDefault(); go(items[index].href); }
    else if (event.key === 'Escape') { setOpen(false); input.current?.blur(); }
  }

  return <div className="command">
    <Icon name="search" />
    <input ref={input} value={text} aria-label="Command" placeholder="Search or type a command — AAPL <GO>, BT MSFT, OPT SPY" spellCheck={false} autoComplete="off"
      role="combobox" aria-expanded={items.length > 0} aria-controls="command-menu" aria-autocomplete="list"
      aria-activedescendant={items[index] ? `command-${index}` : undefined}
      onChange={event => { setText(event.target.value); setIndex(0); setOpen(true); }}
      onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 120)} onKeyDown={onKeyDown} />
    <kbd>⌘K</kbd>
    {items.length > 0 && <ul id="command-menu" className="command-menu" role="listbox" aria-label="Commands">
      {items.map((item, i) => <li key={item.href} id={`command-${i}`} role="option" aria-selected={i === index}
        onMouseEnter={() => setIndex(i)} onMouseDown={event => { event.preventDefault(); go(item.href); }}>
        <span>{item.code}</span><span>{item.label}</span>
      </li>)}
    </ul>}
  </div>;
}
