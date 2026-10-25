"""Users, roles, permissions and sessions in the research database (SQLite or Postgres).

Normalized tables:

    roles(id, name, description)                       permissions(id, key, description)
    role_permissions(role_id → roles, permission_id → permissions)
    users(id, username, display_name, email, password_hash, role_id → roles, is_active, created_at, updated_at, last_login_at)
    user_sessions(token_hash, user_id → users, created_at, expires_at, last_seen_at, user_agent)
    password_resets(token_hash, user_id → users, created_at, expires_at, used_at)   (single use, one hour)

Passwords are stored as Argon2id hashes (argon2-cffi, RFC 9106 parameters — see ``hash_password``/``verify`` below);
older werkzeug scrypt/PBKDF2 hashes still verify and are rehashed to Argon2id at the next sign-in. Session tokens are
random 256-bit values; only their SHA-256
is stored, so a copy of the database cannot be used to sign in. Roles and permissions are re-synced from ``roles.py``
on every start.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from werkzeug.security import check_password_hash

from quanterm.storage.research import _now

from . import ownership
from .roles import PERMISSIONS, ROLE_ORDER, ROLES

SESSION_DAYS = 14
USERNAME = re.compile(r'^[a-z0-9][a-z0-9._-]{1,31}$')
MIN_PASSWORD = 10
DEFAULT_WATCHLIST = ('AMZN', 'AAPL', 'MSFT', 'SPY')


class AuthError(ValueError):
    """Bad credentials or an inactive account (never says which)."""


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Password hashing: Argon2id (the OWASP-recommended algorithm). Nothing here invents cryptography — the library chooses
# the salt, encodes the parameters in the hash and compares in constant time.
_HASHER = PasswordHasher()  # Argon2id, 64 MiB memory, 3 passes, 4 lanes (argon2-cffi defaults = RFC 9106 low-memory profile)
_LEGACY = ('scrypt:', 'pbkdf2:')


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify(stored: str, password: str) -> Tuple[bool, bool]:
    """(matches, needs_rehash). Legacy werkzeug hashes always need rehashing once they match."""
    if stored.startswith(_LEGACY):
        ok = check_password_hash(stored, password)
        return ok, ok
    try:
        _HASHER.verify(stored, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False
    return True, _HASHER.check_needs_rehash(stored)


def check_password(password: Any) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD or len(password) > 256:
        raise ValueError(f'passwords need at least {MIN_PASSWORD} characters')
    if password.isalpha() or password.isdigit():
        raise ValueError('use a mix of letters and numbers or symbols')
    return password


class AuthStore:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS roles (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS permissions (id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, description TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS role_permissions (role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE, '
                       'permission_id TEXT NOT NULL REFERENCES permissions(id) ON DELETE CASCADE, PRIMARY KEY (role_id, permission_id))')
            db.execute('CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, email TEXT, '
                       'password_hash TEXT NOT NULL, role_id TEXT NOT NULL REFERENCES roles(id), is_active INTEGER NOT NULL DEFAULT 1, '
                       'created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_login_at TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS user_sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, '
                       'created_at TEXT NOT NULL, expires_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, user_agent TEXT)')
            db.execute('CREATE INDEX IF NOT EXISTS user_sessions_user ON user_sessions (user_id)')
            db.execute('CREATE TABLE IF NOT EXISTS password_resets (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, '
                       'created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT)')
        self.sync_roles()

    # Roles and permissions ----------------------------------------------------------------------------
    def sync_roles(self) -> None:
        with self.store.connect() as db:
            for key, description in PERMISSIONS.items():
                db.execute('INSERT INTO permissions (id, key, description) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET description=excluded.description',
                           (f'perm:{key}', key, description))
            for name, spec in ROLES.items():
                db.execute('INSERT INTO roles (id, name, description) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET description=excluded.description',
                           (f'role:{name}', name, spec['description']))
                db.execute('DELETE FROM role_permissions WHERE role_id=?', (f'role:{name}',))
                for key in spec['permissions']:
                    db.execute('INSERT INTO role_permissions (role_id, permission_id) VALUES (?,?)', (f'role:{name}', f'perm:{key}'))

    def roles(self) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute('SELECT r.name, r.description, p.key FROM roles r LEFT JOIN role_permissions rp ON rp.role_id=r.id '
                              'LEFT JOIN permissions p ON p.id=rp.permission_id').fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for name, description, key in rows:
            out.setdefault(name, {'name': name, 'description': description, 'permissions': []})
            if key:
                out[name]['permissions'].append(key)
        return sorted(out.values(), key=lambda role: ROLE_ORDER.index(role['name']) if role['name'] in ROLE_ORDER else 99)

    def permissions_of(self, role: str) -> List[str]:
        with self.store.connect() as db:
            rows = db.execute('SELECT p.key FROM role_permissions rp JOIN permissions p ON p.id=rp.permission_id WHERE rp.role_id=? ORDER BY p.key',
                              (f'role:{role}',)).fetchall()
        return [row[0] for row in rows]

    # Users ----------------------------------------------------------------------------------------------
    _USER = ('SELECT u.id, u.username, u.display_name, u.email, r.name AS role, u.is_active, u.created_at, u.updated_at, u.last_login_at '
             'FROM users u JOIN roles r ON r.id=u.role_id')

    def _public(self, row: Any) -> Dict[str, Any]:
        user = {key: row[key] for key in ('id', 'username', 'display_name', 'email', 'role', 'created_at', 'updated_at', 'last_login_at')}
        user['is_active'] = bool(row['is_active'])
        user['permissions'] = self.permissions_of(user['role'])
        return user

    def count(self) -> int:
        with self.store.connect() as db:
            return int(db.execute('SELECT COUNT(*) FROM users').fetchone()[0])

    def users(self) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute(self._USER + ' ORDER BY u.created_at').fetchall()
        return [self._public(row) for row in rows]

    def get(self, user_id: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute(self._USER + ' WHERE u.id=?', (user_id,)).fetchone()
        if row is None:
            raise KeyError(user_id)
        return self._public(row)

    def create(self, payload: Any, *, claim: bool = False, active: bool = True) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError('send a JSON object')
        username = str(payload.get('username') or '').strip().lower()
        if not USERNAME.match(username):
            raise ValueError('usernames are 2–32 characters: lowercase letters, numbers, dot, dash or underscore')
        role = payload.get('role') or 'researcher'
        if role not in ROLES:
            raise ValueError(f'role must be one of {", ".join(ROLE_ORDER)}')
        password = check_password(payload.get('password'))
        display = str(payload.get('display_name') or username).strip()[:60] or username
        email = str(payload.get('email') or '').strip()[:120] or None
        if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
            raise ValueError('that email address does not look right')
        key, now = uuid4().hex, _now()
        with self.store.connect() as db:
            if db.execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
                raise ValueError('that username is taken')
            db.execute('INSERT INTO users (id, username, display_name, email, password_hash, role_id, is_active, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                       (key, username, display, email, hash_password(password), f'role:{role}', 1 if active else 0, now, now))
        if claim:
            ownership.claim_unowned(self.store, key)
        self._seed_watchlist(key)
        return self.get(key)

    def _seed_watchlist(self, user_id: str) -> None:
        with self.store.connect() as db:
            if db.execute('SELECT 1 FROM tickers WHERE owner_id=?', (user_id,)).fetchone() is None:
                for symbol in DEFAULT_WATCHLIST:
                    db.execute('INSERT INTO tickers (owner_id, symbol, source, created_at) VALUES (?,?,?,?) ON CONFLICT DO NOTHING', (user_id, symbol, 'yahoo_quotes', _now()))

    def update(self, user_id: str, payload: Any, *, acting: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        current = self.get(user_id)
        if not isinstance(payload, dict):
            raise ValueError('send a JSON object')
        changes: Dict[str, Any] = {}
        if 'display_name' in payload:
            changes['display_name'] = str(payload['display_name']).strip()[:60] or current['username']
        if 'email' in payload:
            email = str(payload['email'] or '').strip()[:120] or None
            if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
                raise ValueError('that email address does not look right')
            changes['email'] = email
        if 'role' in payload:
            if payload['role'] not in ROLES:
                raise ValueError(f'role must be one of {", ".join(ROLE_ORDER)}')
            if current['role'] == 'admin' and payload['role'] != 'admin' and self._admins(excluding=user_id) == 0:
                raise ValueError('keep at least one active admin')
            changes['role_id'] = f"role:{payload['role']}"
        if 'is_active' in payload:
            active = bool(payload['is_active'])
            if not active and acting and acting.get('id') == user_id:
                raise ValueError('you cannot deactivate yourself')
            if not active and current['role'] == 'admin' and self._admins(excluding=user_id) == 0:
                raise ValueError('keep at least one active admin')
            changes['is_active'] = 1 if active else 0
        if 'password' in payload:
            changes['password_hash'] = hash_password(check_password(payload['password']))
        if not changes:
            return current
        changes['updated_at'] = _now()
        assignments = ', '.join(f'{column}=?' for column in changes)
        with self.store.connect() as db:
            db.execute(f'UPDATE users SET {assignments} WHERE id=?', (*changes.values(), user_id))
            if 'password_hash' in changes or changes.get('is_active') == 0:
                db.execute('DELETE FROM user_sessions WHERE user_id=?', (user_id,))  # sign out everywhere
        return self.get(user_id)

    def _admins(self, *, excluding: str = '') -> int:
        with self.store.connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM users WHERE role_id='role:admin' AND is_active=1 AND id<>?", (excluding,)).fetchone()[0])

    def delete(self, user_id: str, *, acting: Optional[Dict[str, Any]] = None, keep_data: bool = False) -> Dict[str, Any]:
        current = self.get(user_id)
        if acting and acting.get('id') == user_id:
            raise ValueError('you cannot delete yourself')
        if current['role'] == 'admin' and self._admins(excluding=user_id) == 0:
            raise ValueError('keep at least one active admin')
        removed = {} if keep_data else ownership.delete_owned(self.store, user_id)
        with self.store.connect() as db:
            db.execute('DELETE FROM user_sessions WHERE user_id=?', (user_id,))
            db.execute('DELETE FROM users WHERE id=?', (user_id,))
        return {'deleted': user_id, 'data_deleted': removed}

    # Sign-in ----------------------------------------------------------------------------------------------
    def authenticate(self, username: Any, password: Any) -> Dict[str, Any]:
        name = str(username or '').strip().lower()
        with self.store.connect() as db:
            row = db.execute('SELECT id, password_hash, is_active FROM users WHERE username=?', (name,)).fetchone()
        # Hash even for unknown users so response time does not reveal which usernames exist.
        valid, stale = verify(row['password_hash'] if row else _DUMMY_HASH, str(password or ''))
        if not row or not valid or not row['is_active']:
            raise AuthError('wrong username or password')
        with self.store.connect() as db:
            db.execute('UPDATE users SET last_login_at=? WHERE id=?', (_now(), row['id']))
            if stale:  # upgrade older hashes (or weaker parameters) to the current Argon2id settings
                db.execute('UPDATE users SET password_hash=? WHERE id=?', (hash_password(str(password)), row['id']))
        return self.get(row['id'])

    def start_session(self, user_id: str, user_agent: str = '') -> Dict[str, Any]:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=SESSION_DAYS)
        with self.store.connect() as db:
            db.execute('DELETE FROM user_sessions WHERE expires_at < ?', (now.isoformat(),))
            db.execute('INSERT INTO user_sessions (token_hash, user_id, created_at, expires_at, last_seen_at, user_agent) VALUES (?,?,?,?,?,?)',
                       (_hash_token(token), user_id, now.isoformat(), expires.isoformat(), now.isoformat(), (user_agent or '')[:200]))
        return {'token': token, 'expires_at': expires.isoformat()}

    def user_for_token(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token or len(token) > 200:
            return None
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as db:
            row = db.execute('SELECT s.user_id, s.last_seen_at FROM user_sessions s JOIN users u ON u.id=s.user_id '
                             'WHERE s.token_hash=? AND s.expires_at > ? AND u.is_active=1', (_hash_token(token), now)).fetchone()
            if row is None:
                return None
            if row['last_seen_at'] < (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat():
                db.execute('UPDATE user_sessions SET last_seen_at=? WHERE token_hash=?', (now, _hash_token(token)))
        return self.get(row['user_id'])

    def end_session(self, token: Optional[str]) -> None:
        if token:
            with self.store.connect() as db:
                db.execute('DELETE FROM user_sessions WHERE token_hash=?', (_hash_token(token),))

    def sessions(self) -> List[Dict[str, Any]]:
        """Unexpired sessions, newest activity first. ``key`` is the stored token hash, never the token."""
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as db:
            rows = db.execute('SELECT s.token_hash, u.username, s.created_at, s.last_seen_at, s.expires_at, s.user_agent FROM user_sessions s '
                              'JOIN users u ON u.id=s.user_id WHERE s.expires_at > ? ORDER BY s.last_seen_at DESC', (now,)).fetchall()
        return [{'key': row['token_hash'], **{k: row[k] for k in ('username', 'created_at', 'last_seen_at', 'expires_at', 'user_agent')}} for row in rows]

    def revoke(self, key: str) -> None:
        with self.store.connect() as db:
            db.execute('DELETE FROM user_sessions WHERE token_hash=?', (key,))

    def sign_out_everywhere(self, user_id: str) -> None:
        with self.store.connect() as db:
            db.execute('DELETE FROM user_sessions WHERE user_id=?', (user_id,))

    # Password resets -------------------------------------------------------------------------------
    def find(self, identifier: Any) -> Optional[Dict[str, Any]]:
        """An active user by username or email (case-insensitive), or None."""
        text = str(identifier or '').strip().lower()
        if not text or len(text) > 200:
            return None
        with self.store.connect() as db:
            row = db.execute('SELECT id FROM users WHERE is_active=1 AND (username=? OR LOWER(email)=?)', (text, text)).fetchone()
        return self.get(row['id']) if row else None

    def start_reset(self, user_id: str) -> str:
        """A single-use reset token valid for an hour; earlier unused tokens for the user stop working."""
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        with self.store.connect() as db:
            db.execute('DELETE FROM password_resets WHERE user_id=? OR expires_at < ?', (user_id, now.isoformat()))
            db.execute('INSERT INTO password_resets (token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)',
                       (_hash_token(token), user_id, now.isoformat(), (now + timedelta(hours=1)).isoformat()))
        return token

    def finish_reset(self, token: Any, password: Any) -> Dict[str, Any]:
        check_password(password)
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as db:
            row = db.execute('SELECT user_id FROM password_resets WHERE token_hash=? AND used_at IS NULL AND expires_at > ?',
                             (_hash_token(str(token or '')), now)).fetchone()
            if row is None:
                raise AuthError('this reset link is invalid or has expired; ask for a new one')
            db.execute('UPDATE password_resets SET used_at=? WHERE token_hash=?', (now, _hash_token(str(token))))
        return self.update(row['user_id'], {'password': password})  # also signs the user out everywhere

    def reset_requested(self) -> Dict[str, str]:
        """user id → when an unused, unexpired reset was requested (shown to administrators)."""
        now = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as db:
            rows = db.execute('SELECT user_id, created_at FROM password_resets WHERE used_at IS NULL AND expires_at > ?', (now,)).fetchall()
        return {row['user_id']: row['created_at'] for row in rows}


_DUMMY_HASH = hash_password('quanterm-dummy-password-1')
