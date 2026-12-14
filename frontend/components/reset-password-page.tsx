"use client";

import { FormEvent, useState } from 'react';
import { errorMessage } from '../lib/format';
import { ErrorBanner } from './ui/feedback';

/** Choosing a new password from a reset link (/reset-password?token=…). */
export function ResetPasswordPage() {
  const [form, setForm] = useState({ password: '', confirm: '' });
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const token = typeof window === 'undefined' ? '' : new URLSearchParams(window.location.search).get('token') ?? '';

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError('');
    if (form.password !== form.confirm) { setError('the passwords do not match'); return; }
    setBusy(true);
    try {
      const response = await fetch('/api/auth/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token, password: form.password }) });
      const found = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(found.error || `Request failed (${response.status}).`);
      setDone(true);
    } catch (failure) { setError(errorMessage(failure, 'Could not reset the password.')); }
    finally { setBusy(false); }
  }

  return <div className="login-page">
    <form className="panel login-card" onSubmit={submit} aria-label="Choose a new password">
      <div className="login-head"><span className="brand-mark" aria-hidden="true">Q</span>
        <div><h1>Choose a new password</h1><p>This link works once and expires an hour after it was sent.</p></div></div>
      {error && <ErrorBanner>{error}</ErrorBanner>}
      <div className="form-body">
        {done ? <>
          <p className="fineprint ok" role="status">Your password was changed and you were signed out everywhere.</p>
          <a className="primary" href="/login">Sign in</a>
        </> : !token ? <p className="fineprint bad">This page needs the link from your reset email. <a className="text-link" href="/login">Ask for a new one</a>.</p> : <>
          <label>New password<input type="password" autoComplete="new-password" required autoFocus value={form.password} onChange={event => setForm({ ...form, password: event.target.value })} /></label>
          <label>Repeat new password<input type="password" autoComplete="new-password" required value={form.confirm} onChange={event => setForm({ ...form, confirm: event.target.value })} /></label>
          <p className="fineprint">At least 10 characters, mixing letters with numbers or symbols.</p>
          <button className="primary" type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save new password'}</button>
        </>}
      </div>
    </form>
  </div>;
}
