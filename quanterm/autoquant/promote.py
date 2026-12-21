"""Candidates produced by passing runs, and their audited, human-gated promotion.

Ladder (one step at a time, each needing an explicit ``confirm`` from the owning user,
recorded with who, when and why):

    shadow ──▶ paper ──▶ candidate ──▶ live_eligible          (any ──▶ retired)

- ``shadow``: reported only. ``paper``: its paper signals are armed through ``LiveSignals``
  (advisory signals, evaluated after each session; QuanTerm places no orders).
- ``candidate`` / ``live_eligible``: review labels with a written justification. QuanTerm has
  no live execution, so ``live_eligible`` hands the decision to a human outside the system.
- ``retired``: its signals are paused.
Nothing moves without a request from a signed-in owner: there is no automatic path upward.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from quanterm.auth.context import owner
from quanterm.storage.research import _pack, _unpack

LADDER = ('shadow', 'paper', 'candidate', 'live_eligible')
STATUSES = LADDER + ('retired',)
MIN_JUSTIFICATION = 20


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CandidateStore:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS autoquant_candidates (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, owner_id TEXT NOT NULL, '
                       'status TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')

    def create(self, run_id: str, body: Dict[str, Any], status: str) -> Dict[str, Any]:
        if status not in ('shadow', 'paper'):
            raise ValueError('new candidates start as shadow or paper')
        record = {**body, 'id': uuid4().hex, 'run_id': run_id, 'status': status, 'created_at': _now(), 'owner_id': owner(),
                  'approvals': [{'from': None, 'to': status, 'by': 'autoquant', 'at': _now(), 'note': 'created by the run'}]}
        with self.store.connect() as db:
            db.execute('INSERT INTO autoquant_candidates VALUES (?,?,?,?,?,?)', (record['id'], run_id, record['owner_id'], status, record['created_at'], _pack(record)))
        return record

    def _save(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self.store.connect() as db:
            db.execute('UPDATE autoquant_candidates SET status=?, body=? WHERE id=? AND owner_id=?', (record['status'], _pack(record), record['id'], owner()))
        return record

    def get(self, key: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM autoquant_candidates WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def for_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM autoquant_candidates WHERE run_id=? AND owner_id=?', (run_id, owner())).fetchone()
        return _unpack(row[0]) if row else None

    def list(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        where, args = ('WHERE owner_id=? AND status=?', (owner(), status)) if status else ('WHERE owner_id=?', (owner(),))
        with self.store.connect() as db:
            rows = db.execute(f'SELECT body FROM autoquant_candidates {where} ORDER BY created_at DESC LIMIT ?', (*args, limit)).fetchall()
        return [_unpack(row[0]) for row in rows]

    def attach_signals(self, key: str, signal_ids: List[str]) -> Dict[str, Any]:
        record = self.get(key)
        record['signals'] = list(dict.fromkeys([*(record.get('signals') or []), *signal_ids]))
        return self._save(record)

    def promote(self, key: str, to: str, *, confirm: bool, note: str = '', arm: Optional[Callable[[Dict[str, Any]], List[str]]] = None,
                pause: Optional[Callable[[List[str]], None]] = None, allow_paper: bool = True) -> Dict[str, Any]:
        """Move one step up the ladder (or retire). ``arm`` registers paper signals; ``pause`` pauses them on retirement."""
        if to not in STATUSES:
            raise ValueError(f'status must be one of {", ".join(STATUSES)}')
        if confirm is not True:
            raise ValueError('promotion needs an explicit confirm: true from the owner')
        record = self.get(key)
        current = record['status']
        note = str(note or '').strip()[:1000]
        if current == 'retired':
            raise ValueError('retired candidates cannot be promoted')
        if to == 'retired':
            if pause and record.get('signals'):
                pause(record['signals'])
        else:
            if LADDER.index(to) != LADDER.index(current) + 1:
                raise ValueError(f'promote one step at a time: {current} → {LADDER[min(LADDER.index(current) + 1, len(LADDER) - 1)]}')
            if to == 'paper':
                if not allow_paper:
                    raise ValueError('this deployment runs AutoQuant in shadow mode (QUANTERM_AUTOQUANT_MODE); paper signals are disabled')
                if arm is None:
                    raise ValueError('cannot register paper signals here')
                record['signals'] = list(dict.fromkeys([*(record.get('signals') or []), *arm(record)]))
            if to in ('candidate', 'live_eligible') and len(note) < MIN_JUSTIFICATION:
                raise ValueError(f'promoting to {to} needs a written justification (at least {MIN_JUSTIFICATION} characters)')
        record['status'] = to
        record['approvals'].append({'from': current, 'to': to, 'by': owner(), 'at': _now(), 'note': note})
        return self._save(record)
