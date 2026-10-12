"use client";
import { usePathname } from 'next/navigation';
import { LinkTabs } from './ui/tabs';

/** Route tabs that highlight the current pathname. */
export function RouteTabs({ items, label }: { items: readonly { href: string; label: string }[]; label: string }) {
  return <LinkTabs items={items} active={usePathname()} label={label} />;
}
