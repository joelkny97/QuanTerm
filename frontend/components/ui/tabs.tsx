import Link from 'next/link';

/** Route tabs. The caller supplies the active href so this stays stateless. */
export function LinkTabs({ items, active, label }: { items: readonly { href: string; label: string }[]; active: string; label: string }) {
  return <nav className="tabs" aria-label={label}>
    {items.map(item => <Link key={item.href} href={item.href} aria-current={item.href === active ? 'page' : undefined}>{item.label}</Link>)}
  </nav>;
}

/** In-page tabs rendered as pressed buttons. */
export function ButtonTabs<T extends string>({ items, active, onSelect, label, disabled }: {
  items: readonly (readonly [T, string])[]; active: T; onSelect: (key: T) => void; label: string; disabled?: boolean;
}) {
  return <div className="tabs" role="group" aria-label={label}>
    {items.map(([key, text]) => <button key={key} type="button" disabled={disabled} aria-pressed={key === active} onClick={() => onSelect(key)}>{text}</button>)}
  </div>;
}
