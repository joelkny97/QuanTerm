"use client";

import { FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import type { User } from '../lib/session';
import { Avatar } from './shell/user-menu';
import { ErrorBanner } from './ui/feedback';
import { PageHeading, Panel } from './ui/panel';

interface Role { name: User['role']; description: string; permissions: string[] }
interface Catalog { roles: Role[]; permissions: { key: string; description: string }[]; order: User['role'][] }
const EMPTY = { username: '', display_name: '', email: '', role: 'researcher' as User['role'], password: '' };
const total = (data?: Record<string, number>) => Object.values(data ?? {}).reduce((sum, value) => sum + value, 0);

/** Administrators: create users, change roles, deactivate, reset passwords, delete users and their data; the role matrix. */
export function UsersAdmin() {
  const [users, setUsers] = useState<User[]>([]);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [me, setMe] = useState<User | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    const [found, roles, current] = await Promise.all([api<{ users: User[] }>('v1/auth/users'), api<Catalog>('v1/auth/roles'),
      fetch('/api/auth/me', { cache: 'no-store' }).then(response => response.json())]);
    setUsers(found.users); setCatalog(roles); setMe(current.user);
  }, []);
  useEffect(() => { load().catch(failure => setError(errorMessage(failure))); }, [load]);

  async function run(action: () => Promise<unknown>, done: string) {
    setError(''); setNotice('');
    try { await action(); setNotice(done); await load(); }
    catch (failure) { setError(errorMessage(failure)); }
  }

  function create(event: FormEvent) {
    event.preventDefault();
    void run(async () => { await api('v1/auth/users', { method: 'POST', body: JSON.stringify(form) }); setForm(EMPTY); }, `Created ${form.username}.`);
  }

  return <div className="page">
    <PageHeading eyebrow="Settings" title="Users & roles" description="Everyone's research, backtests, models, forecasts, portfolios, balance sheets and notebooks are private to them. Market data is shared.">
      <a className="text-link" href="/admin/" target="_blank" rel="noreferrer">Open admin console ↗</a>
    </PageHeading>
    {error && <ErrorBanner onDismiss={() => setError('')}>{error}</ErrorBanner>}
    {notice && <p className="fineprint ok" role="status">{notice}</p>}
    <Panel title="Users" subtitle={`${users.length} account${users.length === 1 ? '' : 's'}`}>
      <div className="table-scroll"><table className="users-table"><thead><tr><th>User</th><th>Role</th><th>Status</th><th>Saved items</th><th>Last sign-in</th><th /></tr></thead>
        <tbody>{users.map(user => {
          const self = user.id === me?.id;
          return <tr key={user.id} className={user.is_active ? '' : 'inactive'}>
            <td className="text"><span className="user-cell"><Avatar user={user} size={26} /><span><strong>{user.display_name}</strong><small>@{user.username}{user.email ? ` · ${user.email}` : ''}{self ? ' · you' : ''}</small>{user.reset_requested_at && <span className="subtle-badge reset-badge" title={`Requested ${new Date(user.reset_requested_at).toLocaleString()}; the link is in the API log unless email is configured`}>reset requested</span>}</span></span></td>
            <td><select aria-label={`Role for ${user.username}`} value={user.role} disabled={self} title={self ? 'Another administrator can change your role' : undefined}
              onChange={event => void run(() => api(`v1/auth/users/${user.id}`, { method: 'PATCH', body: JSON.stringify({ role: event.target.value }) }), `${user.username} is now ${event.target.value}.`)}>
              {catalog?.order.map(role => <option key={role} value={role}>{role}</option>)}</select></td>
            <td><button type="button" className="text-button" disabled={self} onClick={() => void run(() => api(`v1/auth/users/${user.id}`, { method: 'PATCH', body: JSON.stringify({ is_active: !user.is_active }) }), `${user.username} ${user.is_active ? 'deactivated' : 'activated'}.`)}>
              {user.is_active ? 'Active · deactivate' : 'Inactive · activate'}</button></td>
            <td title={Object.entries(user.data ?? {}).map(([table, count]) => `${table}: ${count}`).join('\n') || 'nothing saved'}>{total(user.data)}</td>
            <td>{user.last_login_at ? new Date(user.last_login_at).toLocaleString() : 'never'}</td>
            <td><div className="button-row">
              <button type="button" className="text-button" disabled={self} title={self ? 'Change your own password on your account page' : undefined} onClick={() => {
                const password = prompt(`New password for ${user.username} (at least 10 characters, letters and numbers or symbols):`);
                if (password) void run(() => api(`v1/auth/users/${user.id}`, { method: 'PATCH', body: JSON.stringify({ password }) }), `Password changed for ${user.username}; they were signed out.`);
              }}>Reset password</button>
              <button type="button" className="text-button danger" disabled={!total(user.data)} onClick={() => {
                if (confirm(`Delete everything ${user.username} has saved (${total(user.data)} items)? The account stays.`)) void run(() => api(`v1/auth/users/${user.id}/data`, { method: 'DELETE' }), `Deleted ${user.username}'s saved work.`);
              }}>Delete data</button>
              <button type="button" className="text-button danger" disabled={self} onClick={() => {
                if (confirm(`Delete ${user.username} and everything they saved? This cannot be undone.`)) void run(() => api(`v1/auth/users/${user.id}`, { method: 'DELETE' }), `Deleted ${user.username}.`);
              }}>Delete user</button>
            </div></td>
          </tr>;
        })}</tbody></table></div>
    </Panel>
    <Panel title="Add a user" subtitle="They sign in with this username and password and can change the password from their account page">
      <form className="form-body users-form" onSubmit={create}>
        <div className="field-pair">
          <label>Username<input required value={form.username} autoComplete="off" onChange={event => setForm({ ...form, username: event.target.value.toLowerCase() })} /></label>
          <label>Display name <span>optional</span><input value={form.display_name} onChange={event => setForm({ ...form, display_name: event.target.value })} /></label>
          <label>Email <span>optional</span><input type="email" value={form.email} onChange={event => setForm({ ...form, email: event.target.value })} /></label>
          <label>Role<select value={form.role} onChange={event => setForm({ ...form, role: event.target.value as User['role'] })}>{catalog?.order.map(role => <option key={role} value={role}>{role}</option>)}</select></label>
          <label>Temporary password<input required type="password" autoComplete="new-password" value={form.password} onChange={event => setForm({ ...form, password: event.target.value })} /></label>
        </div>
        <p className="fineprint">{catalog?.roles.find(role => role.name === form.role)?.description}.</p>
        <button className="primary" type="submit">Add user</button>
      </form>
    </Panel>
    {catalog && <Panel title="Roles and permissions" subtitle="Seeded from quanterm/auth/roles.py on every start">
      <div className="table-scroll"><table className="roles-table"><thead><tr><th>Permission</th>{catalog.order.map(role => <th key={role}>{role}</th>)}</tr></thead>
        <tbody>{catalog.permissions.map(permission => <tr key={permission.key}>
          <td className="text"><code>{permission.key}</code><small>{permission.description}</small></td>
          {catalog.order.map(role => <td key={role} aria-label={`${role} ${catalog.roles.find(item => item.name === role)?.permissions.includes(permission.key) ? 'has' : 'lacks'} ${permission.key}`}>
            {catalog.roles.find(item => item.name === role)?.permissions.includes(permission.key) ? '✓' : ''}</td>)}
        </tr>)}</tbody></table></div>
    </Panel>}
  </div>;
}
