"use client";

import { FormEvent, useEffect, useState } from 'react';
import { errorMessage } from '../lib/format';
import { safeNext, type AuthStatus } from '../lib/session';
import { ErrorBanner } from './ui/feedback';

async function auth<T>(action: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/auth/${action}`, { method: body ? 'POST' : 'GET', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  const found = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(found.error || `Request failed (${response.status}).`);
  return found as T;
}

const EMPTY = { username: '', password: '', confirm: '', display_name: '', email: '', role: 'researcher' };

/** Standard sign-in, account creation and forgotten passwords. Nothing on this public page describes admin functions. */
export function LoginPage() {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [mode, setMode] = useState<'signin' | 'register' | 'forgot'>('signin');
  const [sent, setSent] = useState('');
  const [form, setForm] = useState(EMPTY);
  const [pending, setPending] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const next = typeof window === 'undefined' ? '/' : safeNext(new URLSearchParams(window.location.search).get('next'));

  useEffect(() => {
    auth<AuthStatus>('status').then(found => {
      setStatus(found);
      if (found.user) window.location.replace(next);  // already signed in
      if (new URLSearchParams(window.location.search).get('create') === '1' && found.signup !== 'off') setMode('register');
    }).catch(failure => setError(errorMessage(failure, 'The research service is unavailable.')));
  }, [next]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!status) return;
    setBusy(true); setError('');
    try {
      if (mode === 'forgot') {
        const reply = await auth<{ message: string }>('forgot', { identifier: form.username });
        setSent(reply.message); setBusy(false);
        return;
      }
      if (mode === 'register') {
        if (form.password !== form.confirm) throw new Error('the passwords do not match');
        const created = await auth<{ pending?: boolean }>('register', { username: form.username, password: form.password, role: form.role,
          display_name: form.display_name || undefined, email: form.email || undefined });
        if (created.pending) {
          setPending(form.username); setForm(EMPTY); setMode('signin'); setBusy(false);
          return;
        }
      } else {
        await auth('login', { username: form.username, password: form.password });
      }
      window.location.replace(next);
    } catch (failure) {
      setError(errorMessage(failure, mode === 'register' ? 'Could not create the account.' : 'Could not sign in.'));
      setBusy(false);
    }
  }

  const register = mode === 'register';
  if (mode === 'forgot') return <div className="login-page">
    <form className="panel login-card" onSubmit={submit} aria-label="Reset your password">
      <div className="login-head"><span className="brand-mark" aria-hidden="true">Q</span>
        <div><h1>Reset your password</h1><p>Enter your username or email and we will send you a link to choose a new password.</p></div></div>
      {error && <ErrorBanner>{error}</ErrorBanner>}
      <div className="form-body">
        {sent ? <p className="fineprint ok" role="status">{sent}</p> : <>
          <label>Username or email<input name="identifier" autoComplete="username" required autoFocus value={form.username} onChange={event => setForm({ ...form, username: event.target.value })} /></label>
          <button className="primary" type="submit" disabled={busy}>{busy ? 'Sending…' : 'Send reset link'}</button>
        </>}
        <button type="button" className="text-button" onClick={() => { setMode('signin'); setSent(''); setError(''); }}>Back to sign in</button>
      </div>
    </form>
  </div>;
  const canRegister = !!status?.enabled && status.signup !== 'off';
  return <div className="login-page">
    <form className="panel login-card" onSubmit={submit} aria-label={register ? 'Create an account' : 'Sign in'}>
      <div className="login-head">
        <span className="brand-mark" aria-hidden="true">Q</span>
        <div><h1>{register ? 'Create your QuanTerm account' : 'Sign in to QuanTerm'}</h1>
          <p>Your research, backtests, models and portfolios are private to your account.</p></div>
      </div>
      {canRegister && <div className="tabs login-tabs" role="group" aria-label="Account">
        <button type="button" aria-pressed={!register} onClick={() => { setMode('signin'); setError(''); }}>Sign in</button>
        <button type="button" aria-pressed={register} onClick={() => { setMode('register'); setError(''); setPending(''); }}>Create account</button>
      </div>}
      {error && <ErrorBanner>{error}</ErrorBanner>}
      {pending && <p className="fineprint ok" role="status">Account {pending} created. It is waiting for approval; you can sign in once it is approved.</p>}
      {status && !status.enabled && <p className="fineprint">Sign-in is turned off on this server (QUANTERM_AUTH=off): continue as the local user.</p>}
      <div className="form-body">
        <label>Username<input name="username" autoComplete="username" required={status?.enabled !== false} autoFocus value={form.username}
          onChange={event => setForm({ ...form, username: event.target.value.toLowerCase() })} /></label>
        {register && <>
          <div className="field-pair">
            <label>Display name <span>optional</span><input name="display_name" autoComplete="name" value={form.display_name} onChange={event => setForm({ ...form, display_name: event.target.value })} /></label>
            <label>Email <span>optional</span><input name="email" type="email" autoComplete="email" value={form.email} onChange={event => setForm({ ...form, email: event.target.value })} /></label>
          </div>
          <fieldset className="role-picker">
            <legend>Role</legend>
            {status?.signup_roles?.map(role => <label key={role.name} className={`role-option ${form.role === role.name ? 'selected' : ''}`}>
              <input type="radio" name="role" value={role.name} checked={form.role === role.name} onChange={() => setForm({ ...form, role: role.name })} />
              <span><strong>{role.name[0].toUpperCase() + role.name.slice(1)}</strong><small>{role.description}</small></span>
            </label>)}
          </fieldset>
        </>}
        <label>Password<input name="password" type="password" autoComplete={register ? 'new-password' : 'current-password'} required={status?.enabled !== false} value={form.password}
          onChange={event => setForm({ ...form, password: event.target.value })} /></label>
        {register && <label>Repeat password<input name="confirm" type="password" autoComplete="new-password" required value={form.confirm} onChange={event => setForm({ ...form, confirm: event.target.value })} /></label>}
        {register && <p className="fineprint">At least 10 characters, mixing letters with numbers or symbols.{status?.signup === 'approval' ? ' New accounts need approval before first sign-in.' : ''}</p>}
        <button className="primary" type="submit" disabled={busy || !status}>{busy ? (register ? 'Creating…' : 'Signing in…') : register ? 'Create account' : status?.enabled === false ? 'Continue' : 'Sign in'}</button>
        {!register && status?.enabled !== false && <button type="button" className="text-button" onClick={() => { setMode('forgot'); setError(''); setSent(''); }}>Forgot password?</button>}
        <p className="fineprint">The market overview on the <a className="text-link" href="/">home page</a> is open to everyone.</p>
      </div>
    </form>
  </div>;
}
