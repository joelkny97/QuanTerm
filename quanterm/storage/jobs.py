"""Durable background-job records shared by the API process and Celery workers.

Inputs are stored with the record so broker messages carry only the job ID.
Inputs are cleared once a job reaches a terminal state; results live in the
existing runs / paper_backtests tables.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from quanterm.auth.context import owner

from .research import _now, _pack, _unpack

ACTIVE = ('queued', 'running')
TERMINAL = ('succeeded', 'failed', 'cancelled')
_SUMMARY = 'id,kind,status,symbol,strategy,created_at,started_at,completed_at,progress,stage,error,owner_id'


class JobStore:
    def __init__(self, store) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, symbol TEXT NOT NULL, strategy TEXT NOT NULL, '
                       'created_at TEXT NOT NULL, started_at TEXT, completed_at TEXT, progress REAL NOT NULL, stage TEXT, error TEXT, params BLOB)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'jobs')

    @staticmethod
    def _summary(row) -> Dict[str, Any]:
        return {key: row[key] for key in _SUMMARY.split(',')}

    def create(self, key: str, kind: str, symbol: str, strategy: str, params: Dict[str, Any]) -> Dict[str, Any]:
        with self.store.connect() as db:
            db.execute('INSERT INTO jobs (id, kind, status, symbol, strategy, created_at, started_at, completed_at, progress, stage, error, params, owner_id) '
                       'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (key, kind, 'queued', symbol, strategy, _now(), None, None, 0.0, 'queued', None, _pack(params), owner()))
        return self.get(key)

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self.store.connect() as db:
            row = db.execute(f'SELECT {_SUMMARY} FROM jobs WHERE id=?', (key,)).fetchone()
        return self._summary(row) if row else None

    def params(self, key: str) -> Optional[Dict[str, Any]]:
        with self.store.connect() as db:
            row = db.execute('SELECT params FROM jobs WHERE id=?', (key,)).fetchone()
        return _unpack(row[0]) if row and row[0] is not None else None

    def list(self, kind: Optional[str] = None, limit: int = 20) -> list[Dict[str, Any]]:
        """The current user's jobs. (``get``, ``claim``, ``progress`` and ``finish`` work by id for the workers.)"""
        where, args = ('WHERE owner_id=? AND kind=?', (owner(), kind)) if kind else ('WHERE owner_id=?', (owner(),))
        with self.store.connect() as db:
            rows = db.execute(f'SELECT {_SUMMARY} FROM jobs {where} ORDER BY created_at DESC LIMIT ?', (*args, limit)).fetchall()
        return [self._summary(row) for row in rows]

    def active_count(self, kind: str) -> int:
        with self.store.connect() as db:
            return db.execute("SELECT COUNT(*) FROM jobs WHERE kind=? AND status IN ('queued','running')", (kind,)).fetchone()[0]

    def claim(self, key: str) -> bool:
        """Move a queued job to running. Redelivered running jobs may be claimed again."""
        with self.store.connect() as db:
            cursor = db.execute("UPDATE jobs SET status='running', stage='running', started_at=COALESCE(started_at, ?) WHERE id=? AND status IN ('queued','running')", (_now(), key))
            return cursor.rowcount == 1

    def progress(self, key: str, value: float, stage: str) -> None:
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET progress=?, stage=? WHERE id=? AND status='running'", (max(0.0, min(1.0, float(value))), stage, key))

    def finish(self, key: str, status: str, error: Optional[str] = None) -> bool:
        if status not in TERMINAL:
            raise ValueError('unknown terminal status')
        with self.store.connect() as db:
            cursor = db.execute("UPDATE jobs SET status=?, error=?, stage=?, completed_at=?, progress=?, params=NULL WHERE id=? AND status IN ('queued','running')",
                                (status, error, status, _now(), 1.0 if status == 'succeeded' else 0.0, key))
            return cursor.rowcount == 1

    def cancel(self, key: str) -> bool:
        return self.finish(key, 'cancelled', 'Cancelled by request.')

    def delete(self, key: str) -> None:
        job = self.get(key)
        if job and job['status'] in ACTIVE:
            raise ValueError('cannot change a running job')
        with self.store.connect() as db:
            db.execute('DELETE FROM jobs WHERE id=?', (key,))

    def prune(self, keep: int = 500) -> int:
        """Delete the oldest terminal records beyond `keep`; results stay in their own tables."""
        with self.store.connect() as db:
            cursor = db.execute("DELETE FROM jobs WHERE status IN ('succeeded','failed','cancelled') AND id NOT IN "
                                "(SELECT id FROM jobs ORDER BY created_at DESC LIMIT ?)", (keep,))
            return cursor.rowcount
