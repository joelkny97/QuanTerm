"""Who may pass the tracing gate (the nginx proxy in front of Langfuse): administrators who came through the admin console.

1. In the console (signed in, ``users.manage``), "Tracing → Langfuse" issues a single-use **ticket**: random, stored
   hashed, valid for 60 seconds, tied to the admin's current app session.
2. The gate's ``/_qt/enter`` trades the ticket for a **gate session** (random, stored hashed, at most 8 hours), set as
   an HttpOnly cookie on the gate's own address.
3. On every request the gate asks ``check``: the gate session must be unexpired, its app session still alive, and its
   user active with ``users.manage``.

A gate session references the app session that created it (``ON DELETE CASCADE``), so signing out, revoking that
session in the console, deactivating the user, changing their password or "sign out everywhere" all end gate access.
A role change takes effect at the next request because the permission is checked every time.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

TICKET_SECONDS = 60
SESSION_HOURS = 8
COOKIE = 'qt_tracing'
PERMISSION = 'users.manage'


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def safe_next(value: Optional[str]) -> str:
    """Only paths on the gate itself: '/project/…', never another host or protocol-relative URL."""
    if not value or not value.startswith('/') or value.startswith('//') or '\\' in value or len(value) > 500:
        return '/'
    return value


class TracingGate:
    def __init__(self, store: Any, users: Any) -> None:
        self.store, self.users = store, users
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS tracing_tickets (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, '
                       'app_session TEXT REFERENCES user_sessions(token_hash) ON DELETE CASCADE, next TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS tracing_sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, '
                       'app_session TEXT REFERENCES user_sessions(token_hash) ON DELETE CASCADE, created_at TEXT NOT NULL, expires_at TEXT NOT NULL)')

    def issue_ticket(self, user_id: str, app_token: Optional[str], next_path: str = '/') -> str:
        """``app_token`` is the admin's session token (None only when sign-in is off and the local admin is acting)."""
        ticket, now = secrets.token_urlsafe(32), _now()
        with self.store.connect() as db:
            db.execute('DELETE FROM tracing_tickets WHERE expires_at < ? OR used_at IS NOT NULL', (now.isoformat(),))
            db.execute('INSERT INTO tracing_tickets (token_hash, user_id, app_session, next, created_at, expires_at) VALUES (?,?,?,?,?,?)',
                       (_hash(ticket), user_id, _hash(app_token) if app_token else None, safe_next(next_path), now.isoformat(),
                        (now + timedelta(seconds=TICKET_SECONDS)).isoformat()))
        return ticket

    def redeem(self, ticket: Optional[str]) -> Optional[Tuple[str, str]]:
        """A valid ticket, used once: (gate session token, next path). None when unknown, used or expired."""
        if not ticket or len(ticket) > 200:
            return None
        now = _now()
        with self.store.connect() as db:
            row = db.execute('SELECT user_id, app_session, next FROM tracing_tickets WHERE token_hash=? AND used_at IS NULL AND expires_at > ?',
                             (_hash(ticket), now.isoformat())).fetchone()
            if row is None:
                return None
            used = db.execute('UPDATE tracing_tickets SET used_at=? WHERE token_hash=? AND used_at IS NULL', (now.isoformat(), _hash(ticket)))
            if getattr(used, 'rowcount', 1) == 0:
                return None  # another request redeemed it first
            if not self._allowed(db, row['user_id'], row['app_session']):
                return None
            session = secrets.token_urlsafe(32)
            db.execute('DELETE FROM tracing_sessions WHERE expires_at < ?', (now.isoformat(),))
            db.execute('INSERT INTO tracing_sessions (token_hash, user_id, app_session, created_at, expires_at) VALUES (?,?,?,?,?)',
                       (_hash(session), row['user_id'], row['app_session'], now.isoformat(), (now + timedelta(hours=SESSION_HOURS)).isoformat()))
        return session, row['next']

    def _allowed(self, db: Any, user_id: str, app_session: Optional[str]) -> bool:
        now = _now().isoformat()
        if app_session is not None:
            alive = db.execute('SELECT 1 FROM user_sessions WHERE token_hash=? AND user_id=? AND expires_at > ?', (app_session, user_id, now)).fetchone()
            if alive is None:
                return False
        try:
            user = self.users.get(user_id)
        except KeyError:
            return user_id == 'local' and app_session is None  # sign-in turned off: the built-in local admin
        return bool(user['is_active']) and PERMISSION in user['permissions']

    def check(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        """The gate session's user when it may pass, else None."""
        if not token or len(token) > 200:
            return None
        with self.store.connect() as db:
            row = db.execute('SELECT user_id, app_session FROM tracing_sessions WHERE token_hash=? AND expires_at > ?', (_hash(token), _now().isoformat())).fetchone()
            if row is None or not self._allowed(db, row['user_id'], row['app_session']):
                return None
        return {'user_id': row['user_id']}

    def end(self, token: Optional[str]) -> None:
        if token:
            with self.store.connect() as db:
                db.execute('DELETE FROM tracing_sessions WHERE token_hash=?', (_hash(token),))
