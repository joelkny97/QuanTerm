"""Tracing settings, kept in the research database and edited in the admin console's Tracing view.

Values saved in the console win over the environment (``LANGFUSE_HOST``, ``LANGFUSE_PUBLIC_KEY``, ``LANGFUSE_SECRET_KEY``,
``QUANTERM_TRACING_GATE_URL``, ``QUANTERM_TRACING``). The secret key is stored encrypted and never returned. Tracing is
off until an administrator turns it on.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, Optional

from quanterm.core import secrets
from quanterm.storage.research import _now

FIELDS = ('enabled', 'host', 'public_key', 'secret_key', 'gate_url')
ENV = {'enabled': 'QUANTERM_TRACING', 'host': 'LANGFUSE_HOST', 'public_key': 'LANGFUSE_PUBLIC_KEY', 'secret_key': 'LANGFUSE_SECRET_KEY',
       'gate_url': 'QUANTERM_TRACING_GATE_URL'}
DEFAULTS = {'enabled': '0', 'host': 'http://langfuse-web:3000', 'public_key': '', 'secret_key': '', 'gate_url': 'http://127.0.0.1:3100'}
CACHE_SECONDS = 10

_cache: Dict[str, Any] = {}
_lock = threading.Lock()


class TracingSettings:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS tracing_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT)')

    def _saved(self) -> Dict[str, str]:
        with self.store.connect() as db:
            return {row[0]: row[1] for row in db.execute('SELECT key, value FROM tracing_settings').fetchall()}

    def current(self) -> Dict[str, Any]:
        """Effective settings (secret decrypted, for the server only), cached briefly per database."""
        key = getattr(self.store, 'path', id(self.store))
        with _lock:
            hit = _cache.get(key)
            if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
                return dict(hit[1])
        saved = self._saved()
        out: Dict[str, Any] = {}
        for field in FIELDS:
            if field in saved:
                value = secrets.unseal(saved[field]) if field == 'secret_key' else saved[field]
                origin = 'console'
            elif os.environ.get(ENV[field]):
                value, origin = os.environ[ENV[field]], 'environment'
            else:
                value, origin = DEFAULTS[field], None
            out[field], out[f'{field}_origin'] = value, origin
        out['enabled'] = str(out['enabled']).strip().lower() in ('1', 'true', 'on', 'yes')
        out['configured'] = bool(out['host'] and out['public_key'] and out['secret_key'])
        with _lock:
            _cache[key] = (time.monotonic(), dict(out))
        return out

    def public(self) -> Dict[str, Any]:
        """What the console shows: never the secret key, only whether one is set and its last characters."""
        current = self.current()
        view = {key: value for key, value in current.items() if not key.startswith('secret_key')}
        view['secret_key_set'] = bool(current['secret_key'])
        view['secret_key_hint'] = secrets.hint(current['secret_key']) if current['secret_key'] else None
        view['secret_key_origin'] = current['secret_key_origin']
        return view

    def update(self, changes: Dict[str, Any], *, by: Optional[str] = None) -> Dict[str, Any]:
        rows = {}
        for field, value in changes.items():
            if field not in FIELDS:
                raise ValueError(f'unknown tracing setting {field}')
            if field == 'enabled':
                rows[field] = '1' if value in (True, '1', 'true', 'on', 'y', 'yes') else '0'
                continue
            text = str(value or '').strip()
            if field == 'secret_key' and not text:
                continue  # blank keeps the saved key
            if len(text) > 500 or '\n' in text:
                raise ValueError(f'{field} must be one line of at most 500 characters')
            if field in ('host', 'gate_url') and text and not text.startswith(('http://', 'https://')):
                raise ValueError(f'{field} must start with http:// or https://')
            rows[field] = secrets.seal(text) if field == 'secret_key' else text.rstrip('/') if field in ('host', 'gate_url') else text
        with self.store.connect() as db:
            for field, value in rows.items():
                db.execute('INSERT INTO tracing_settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) '
                           'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by',
                           (field, value, _now(), by))
        invalidate()
        return self.public()

    def clear_secret(self) -> Dict[str, Any]:
        with self.store.connect() as db:
            db.execute("DELETE FROM tracing_settings WHERE key='secret_key'")
        invalidate()
        return self.public()


def invalidate() -> None:
    with _lock:
        _cache.clear()
