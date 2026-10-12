"use client";
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { isActive, NAV } from '../../lib/nav';
import { Icon } from './icons';

function toggleRail() {
  const root = document.documentElement;
  const next = root.dataset.rail === 'collapsed' ? 'expanded' : 'collapsed';
  root.dataset.rail = next;
  try { localStorage.setItem('qt-rail', next); } catch { /* Preference is optional. */ }
}

export function RailNav() {
  const path = usePathname();
  return <nav className="rail" aria-label="Main navigation">
    {NAV.map(item => {
      const active = isActive(item, path);
      return <Link key={item.href} href={item.href} className={active ? 'active' : ''} aria-current={active ? 'page' : undefined} title={item.label}>
        <Icon name={item.icon} /><span>{item.label}</span>
      </Link>;
    })}
    <button type="button" className="icon-button rail-toggle" aria-label="Collapse or expand navigation" onClick={toggleRail}><Icon name="collapse" /></button>
  </nav>;
}
