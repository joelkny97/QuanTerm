"use client";

import { useEffect, useRef, useState } from 'react';
import { avatarHue, can, initials, type User } from '../../lib/session';

const ROLE_LABELS: Record<User['role'], string> = { admin: 'Administrator', developer: 'Developer', researcher: 'Researcher', analyst: 'Analyst' };

export function Avatar({ user, size = 28 }: { user: Pick<User, 'username' | 'display_name'>; size?: number }) {
  return <span className="avatar" aria-hidden="true" style={{ width: size, height: size, fontSize: size * 0.4, background: `hsl(${avatarHue(user.username)} 55% 42%)` }}>
    {initials(user.display_name || user.username)}
  </span>;
}

/** Top-right of the navbar: the signed-in user's avatar with their account, admin and sign-out links; "Sign in" otherwise. */
export function UserMenu() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetch('/api/auth/me', { cache: 'no-store' }).then(response => response.ok ? response.json() : { user: null }).then(found => setUser(found.user ?? null)).catch(() => setUser(null));
  }, []);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent ? event.key === 'Escape' : !menu.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);

  async function signOut() {
    await fetch('/api/auth/logout', { method: 'POST' }).catch(() => undefined);
    window.location.assign('/');
  }

  if (user === undefined) return <span className="user-menu placeholder" aria-hidden="true" />;
  if (!user) return <a className="secondary user-signin" href={`/login?next=${encodeURIComponent(typeof window === 'undefined' ? '/' : window.location.pathname)}`}>Sign in</a>;
  return <div className="user-menu" ref={menu}>
    <button type="button" className="user-button" aria-haspopup="menu" aria-expanded={open} aria-label={`Account: ${user.display_name}`} onClick={() => setOpen(!open)}>
      <Avatar user={user} />
      <span className="user-name hide-mobile">{user.display_name}</span>
    </button>
    {open && <div className="user-dropdown" role="menu">
      <div className="user-card"><Avatar user={user} size={36} /><div><strong>{user.display_name}</strong><span>@{user.username} · {ROLE_LABELS[user.role]}</span></div></div>
      <a role="menuitem" href="/account">Your account</a>
      {can(user, 'users.manage') && <a role="menuitem" href="/settings/users">Users &amp; roles</a>}
      <button type="button" role="menuitem" onClick={() => void signOut()}>Sign out</button>
    </div>}
  </div>;
}
