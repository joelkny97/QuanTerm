"use client";

import { FormEvent, useEffect, useState } from 'react';
import { errorMessage } from '../lib/format';
import type { User } from '../lib/session';
import { Avatar } from './shell/user-menu';
import { ErrorBanner } from './ui/feedback';
import { PageHeading, Panel } from './ui/panel';

async function me(body?: unknown): Promise<User> {
  const response = await fetch('/api/auth/me', { method: body ? 'PATCH' : 'GET', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  const found = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(found.error || `Request failed (${response.status}).`);
  return found.user;
}

/** Your profile and password. */
export function AccountPage() {
  const [user, setUser] = useState<User | null>(null);
  const [profile, setProfile] = useState({ display_name: '', email: '' });
  const [password, setPassword] = useState({ current_password: '', password: '', confirm: '' });
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => { me().then(found => { setUser(found); setProfile({ display_name: found.display_name, email: found.email ?? '' }); }).catch(failure => setError(errorMessage(failure))); }, []);

  async function save(event: FormEvent, body: Record<string, string>, done: string) {
    event.preventDefault();
    setError(''); setNotice('');
    try { setUser(await me(body)); setNotice(done); }
    catch (failure) { setError(errorMessage(failure)); }
  }

  if (!user) return <div className="page">{error ? <ErrorBanner>{error}</ErrorBanner> : <p className="fineprint">Loading your account…</p>}</div>;
  return <div className="page">
    <PageHeading eyebrow="Account" title={user.display_name} description={`@${user.username} · ${user.role}`}><Avatar user={user} size={44} /></PageHeading>
    {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
    {notice && <p className="fineprint ok" role="status">{notice}</p>}
    <div className="research-grid">
      <Panel title="Profile">
        <form className="form-body" onSubmit={event => void save(event, profile, 'Profile saved.')}>
          <label>Display name<input value={profile.display_name} maxLength={60} onChange={event => setProfile({ ...profile, display_name: event.target.value })} /></label>
          <label>Email<input type="email" value={profile.email} onChange={event => setProfile({ ...profile, email: event.target.value })} /></label>
          <button className="primary" type="submit">Save profile</button>
        </form>
      </Panel>
      <Panel title="Password" subtitle="Changing it signs you out on other devices">
        <form className="form-body" onSubmit={event => {
          if (password.password !== password.confirm) { event.preventDefault(); setError('the new passwords do not match'); return; }
          void save(event, { current_password: password.current_password, password: password.password }, 'Password changed.');
          setPassword({ current_password: '', password: '', confirm: '' });
        }}>
          <label>Current password<input type="password" autoComplete="current-password" required value={password.current_password} onChange={event => setPassword({ ...password, current_password: event.target.value })} /></label>
          <label>New password<input type="password" autoComplete="new-password" required value={password.password} onChange={event => setPassword({ ...password, password: event.target.value })} /></label>
          <label>Repeat new password<input type="password" autoComplete="new-password" required value={password.confirm} onChange={event => setPassword({ ...password, confirm: event.target.value })} /></label>
          <button className="primary" type="submit">Change password</button>
        </form>
      </Panel>
      <Panel title="Your permissions" subtitle={`Granted by the ${user.role} role`}>
        <ul className="chips permission-list">{user.permissions.map(permission => <li key={permission}><code>{permission}</code></li>)}</ul>
      </Panel>
    </div>
  </div>;
}
