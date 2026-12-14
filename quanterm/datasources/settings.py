"""Data-source configuration kept in the research database: which providers are on, their API keys, and the default source per kind.

    data_source_settings(provider PK, enabled, secret, updated_at, updated_by)   secret is Fernet-encrypted (core/secrets)
    data_source_defaults(kind PK, source, updated_at, updated_by)

Every module asks ``credential(env_name)`` for a provider key: a key saved in Settings → Data sources wins, then the
environment variable (so servers configured through ``.env`` keep working). ``default_source(kind)`` gives the source
pages and services use when none is chosen. Reads are cached for a few seconds per database, so the API, Celery workers
and command-line tools all follow the same settings.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from quanterm.core import secrets

from .catalog import FALLBACK_DEFAULTS, KINDS, PROVIDERS, SOURCES

CACHE_SECONDS = 10.0
_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_lock = threading.Lock()


def database_url() -> str:
    return os.environ.get('DATABASE_URL') or os.environ.get('QUANTERM_DB_PATH', str(Path(__file__).resolve().parents[2] / 'artifacts/quanterm.sqlite3'))


class DataSourceSettings:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS data_source_settings (provider TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, secret TEXT, '
                       'updated_at TEXT NOT NULL, updated_by TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS data_source_defaults (kind TEXT PRIMARY KEY, source TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT)')

    def snapshot(self) -> Dict[str, Any]:
        """{'providers': {key: {'enabled', 'secret'}}, 'defaults': {kind: source}} straight from the database."""
        with self.store.connect() as db:
            providers = {row['provider']: {'enabled': bool(row['enabled']), 'secret': row['secret']}
                         for row in db.execute('SELECT provider, enabled, secret FROM data_source_settings').fetchall()}
            defaults = {row['kind']: row['source'] for row in db.execute('SELECT kind, source FROM data_source_defaults').fetchall()}
        return {'providers': providers, 'defaults': defaults}

    def update(self, provider: str, *, enabled: Optional[bool] = None, credential: Optional[str] = None, clear: bool = False, by: Optional[str] = None) -> None:
        from quanterm.storage.research import _now
        if provider not in PROVIDERS:
            raise KeyError(provider)
        spec = PROVIDERS[provider].credential
        if (credential is not None or clear) and spec is None:
            raise ValueError(f'{PROVIDERS[provider].label} needs no credential')
        if credential is not None:
            credential = credential.strip()
            if not credential or len(credential) > 500 or any(ch in credential for ch in '\r\n'):
                raise ValueError(f'enter the {spec.label.lower()} on one line')
        current = self.snapshot()['providers'].get(provider, {'enabled': True, 'secret': None})
        new_enabled = current['enabled'] if enabled is None else bool(enabled)
        new_secret = None if clear else (secrets.seal(credential) if credential is not None else current['secret'])
        with self.store.connect() as db:
            db.execute('INSERT INTO data_source_settings (provider, enabled, secret, updated_at, updated_by) VALUES (?,?,?,?,?) '
                       'ON CONFLICT(provider) DO UPDATE SET enabled=excluded.enabled, secret=excluded.secret, updated_at=excluded.updated_at, updated_by=excluded.updated_by',
                       (provider, 1 if new_enabled else 0, new_secret, _now(), by))
        invalidate()

    def set_default(self, kind: str, source: str, *, by: Optional[str] = None) -> None:
        from quanterm.storage.research import _now
        if kind not in KINDS:
            raise ValueError(f'kind must be one of {", ".join(KINDS)}')
        if source not in SOURCES or SOURCES[source].kind != kind:
            raise ValueError(f'{source} is not a {kind} source')
        with self.store.connect() as db:
            db.execute('INSERT INTO data_source_defaults (kind, source, updated_at, updated_by) VALUES (?,?,?,?) '
                       'ON CONFLICT(kind) DO UPDATE SET source=excluded.source, updated_at=excluded.updated_at, updated_by=excluded.updated_by',
                       (kind, source, _now(), by))
        invalidate()


def invalidate() -> None:
    with _lock:
        _cache.clear()


def _state() -> Dict[str, Any]:
    """Cached settings for the configured database; empty when the database is unreachable (environment-only operation)."""
    url = database_url()
    now = time.monotonic()
    with _lock:
        found = _cache.get(url)
        if found and now - found[0] < CACHE_SECONDS:
            return found[1]
    try:
        from quanterm.storage.research import ResearchStore
        state = DataSourceSettings(ResearchStore(url)).snapshot()
    except Exception:
        state = {'providers': {}, 'defaults': {}}
    with _lock:
        _cache[url] = (now, state)
    return state


def stored_credential(provider: str) -> Optional[str]:
    sealed = _state()['providers'].get(provider, {}).get('secret')
    if not sealed:
        return None
    try:
        return secrets.unseal(sealed)
    except ValueError:
        return None  # saved with another secret key: treat as unset until it is entered again


def credential(env: str) -> Optional[str]:
    """The value for a provider credential named by its environment variable: saved in Settings first, then the environment."""
    for key, provider in PROVIDERS.items():
        if provider.credential and provider.credential.env == env:
            stored = stored_credential(key)
            if stored:
                return stored
    value = os.environ.get(env, '').strip()
    return value or None


def credential_origin(provider: str) -> Optional[str]:
    """'settings', 'environment' or None: where the provider's credential currently comes from."""
    spec = PROVIDERS[provider].credential
    if spec is None:
        return None
    if stored_credential(provider):
        return 'settings'
    return 'environment' if os.environ.get(spec.env, '').strip() else None


def provider_enabled(provider: str) -> bool:
    return _state()['providers'].get(provider, {}).get('enabled', True)


def default_source(kind: str) -> str:
    chosen = _state()['defaults'].get(kind)
    return chosen if chosen in SOURCES and SOURCES[chosen].kind == kind else FALLBACK_DEFAULTS[kind]
