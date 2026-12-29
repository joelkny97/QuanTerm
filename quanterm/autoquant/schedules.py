"""Sweeps: saved AutoQuant requests re-run on a schedule (the always-on mode).

A sweep is a validated run request plus an interval. The ``quanterm.autoquant_sweeps`` beat
task (every 15 minutes) submits each due sweep *as its owner*, through the same path as the API
— daily quota, cancel key, ``autoquant`` queue — so a sweep can never exceed what its owner
could do by hand. n8n can drive the same behaviour from outside by calling the runs API; see
docs/autoquant/n8n-workflows/.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from quanterm.auth.context import owner
from quanterm.storage.research import _pack, _unpack

from .config import validate_request

MIN_HOURS, MAX_HOURS = 1, 24 * 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def validate_sweep(payload: Any, *, partial: bool = False) -> Dict[str, Any]:
    if not isinstance(payload, dict) or set(payload) - {'name', 'request', 'every_hours', 'enabled'}:
        raise ValueError('a sweep takes name, request, every_hours and enabled')
    out: Dict[str, Any] = {}
    if 'name' in payload or not partial:
        name = str(payload.get('name') or '').strip()
        if not 1 <= len(name) <= 80:
            raise ValueError('name must be 1–80 characters')
        out['name'] = name
    if 'request' in payload or not partial:
        request = payload.get('request')
        if not isinstance(request, dict) or 'as_of' in request:
            raise ValueError('request must be a run request without as_of (each sweep runs as of now)')
        validate_request(request)  # reject bad requests at save time, not at 3am
        out['request'] = request
    if 'every_hours' in payload or not partial:
        hours = payload.get('every_hours')
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not MIN_HOURS <= hours <= MAX_HOURS:
            raise ValueError(f'every_hours must be between {MIN_HOURS} and {MAX_HOURS}')
        out['every_hours'] = float(hours)
    if 'enabled' in payload:
        if not isinstance(payload['enabled'], bool):
            raise ValueError('enabled must be true or false')
        out['enabled'] = payload['enabled']
    return out


class SweepStore:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS autoquant_sweeps (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')

    def create(self, payload: Any) -> Dict[str, Any]:
        record = {'id': uuid4().hex, 'owner_id': owner(), 'created_at': _now().isoformat(), 'enabled': True, 'last_run_at': None,
                  'last_job_id': None, 'last_error': None, 'runs': 0, **validate_sweep(payload)}
        with self.store.connect() as db:
            db.execute('INSERT INTO autoquant_sweeps VALUES (?,?,?,?)', (record['id'], record['owner_id'], record['created_at'], _pack(record)))
        return record

    def _write(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self.store.connect() as db:
            db.execute('UPDATE autoquant_sweeps SET body=? WHERE id=?', (_pack(record), record['id']))
        return record

    def get(self, key: str, *, any_owner: bool = False) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM autoquant_sweeps WHERE id=?' + ('' if any_owner else ' AND owner_id=?'),
                             (key,) if any_owner else (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def list(self) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute('SELECT body FROM autoquant_sweeps WHERE owner_id=? ORDER BY created_at', (owner(),)).fetchall()
        return [_unpack(row[0]) for row in rows]

    def update(self, key: str, payload: Any) -> Dict[str, Any]:
        return self._write({**self.get(key), **validate_sweep(payload, partial=True)})

    def delete(self, key: str) -> Dict[str, Any]:
        self.get(key)
        with self.store.connect() as db:
            db.execute('DELETE FROM autoquant_sweeps WHERE id=? AND owner_id=?', (key, owner()))
        return {'deleted': key}

    def due(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        moment = now or _now()
        with self.store.connect() as db:
            rows = [_unpack(row[0]) for row in db.execute('SELECT body FROM autoquant_sweeps ORDER BY created_at').fetchall()]
        return [r for r in rows if r.get('enabled') and (r.get('last_run_at') is None or
                moment - datetime.fromisoformat(r['last_run_at']) >= timedelta(hours=r['every_hours']))]

    def run(self, record: Dict[str, Any], submit: Callable[[Dict[str, Any]], Dict[str, Any]], now: Optional[datetime] = None) -> Dict[str, Any]:
        """Submit one sweep as its owner; quota or validation errors are recorded, not raised."""
        from quanterm.auth.context import acting_as, as_owner
        record = dict(record)
        record['last_run_at'] = (now or _now()).isoformat()
        try:
            with acting_as(as_owner(record['owner_id'])):
                job = submit(dict(record['request']))
            record.update(last_job_id=job['id'], last_error=None, runs=int(record.get('runs', 0)) + 1)
        except Exception as exc:
            record['last_error'] = str(exc)[:300] if isinstance(exc, (ValueError, RuntimeError)) else f'submit failed ({type(exc).__name__})'
        return self._write(record)

    def run_due(self, submit: Callable[[Dict[str, Any]], Dict[str, Any]], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        return [self.run(record, submit, now) for record in self.due(now)]
