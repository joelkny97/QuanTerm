"""Research job results and saved research sessions."""
from __future__ import annotations

from typing import Any, Dict, Optional
from uuid import uuid4

from .research import _now, _pack, _unpack
from quanterm.auth.context import owner

MODES = ('rules', 'stats', 'ml', 'custom', 'portfolio')


class ResultStore:
    def __init__(self, store) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS research_results (id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'research_results')

    def save(self, key: str, kind: str, result: Dict[str, Any]) -> None:
        with self.store.connect() as db:
            db.execute('INSERT INTO research_results (id, kind, created_at, body, owner_id) VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body', (key, kind, _now(), _pack(result), owner()))

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM research_results WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        return _unpack(row[0]) if row else None


class SessionStore:
    """Scratchpad state per research session: instruments, dates, pipeline, chosen test and last result IDs."""

    def __init__(self, store) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS research_sessions (id TEXT PRIMARY KEY, name TEXT NOT NULL, mode TEXT NOT NULL, updated_at TEXT NOT NULL, body BLOB NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'research_sessions')

    @staticmethod
    def _clean(data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError('expected a JSON object')
        name, mode, state = data.get('name'), data.get('mode', 'rules'), data.get('state', {})
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('name must contain 1–80 characters')
        if mode not in MODES:
            raise ValueError(f'mode must be one of {", ".join(MODES)}')
        if not isinstance(state, dict) or len(_pack(state)) > 200_000:
            raise ValueError('session state must be an object under 200 KB compressed')
        return {'name': name.strip(), 'mode': mode, 'state': state}

    def list(self) -> list[Dict[str, Any]]:
        with self.store.connect() as db:
            return [dict(row) for row in db.execute('SELECT id,name,mode,updated_at FROM research_sessions WHERE owner_id=? ORDER BY updated_at DESC LIMIT 200', (owner(),))]

    def get(self, key: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT id,name,mode,updated_at,body FROM research_sessions WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return {'id': row['id'], 'name': row['name'], 'mode': row['mode'], 'updated_at': row['updated_at'], 'state': _unpack(row['body'])}

    def create(self, data: Any) -> Dict[str, Any]:
        clean, key = self._clean(data), uuid4().hex
        with self.store.connect() as db:
            db.execute('INSERT INTO research_sessions (id, name, mode, updated_at, body, owner_id) VALUES (?,?,?,?,?,?)', (key, clean['name'], clean['mode'], _now(), _pack(clean['state']), owner()))
        return self.get(key)

    def update(self, key: str, data: Any) -> Dict[str, Any]:
        current = self.get(key)
        clean = self._clean({'name': current['name'], 'mode': current['mode'], 'state': current['state'], **(data if isinstance(data, dict) else {})})
        with self.store.connect() as db:
            db.execute('UPDATE research_sessions SET name=?, mode=?, updated_at=?, body=? WHERE id=? AND owner_id=?', (clean['name'], clean['mode'], _now(), _pack(clean['state']), key, owner()))
        return self.get(key)

    def delete(self, key: str) -> Dict[str, Any]:
        self.get(key)
        with self.store.connect() as db:
            db.execute('DELETE FROM research_sessions WHERE id=? AND owner_id=?', (key, owner()))
        return {'deleted': key}
