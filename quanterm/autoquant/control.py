"""Run control: cooperative cancellation, the daily run quota and the deployment's mode cap.

Cancellation. ``JobKind.run`` never receives its job id, so the API gives every run a
server-generated ``cancel_key`` (kept in the job's params) and binds it to the job id at
submit time. Cancelling marks the key; the orchestrator checks it before every stage and
stops cleanly, marking the rest skipped. Works for the Celery and the local backends.

Quota. ``QUANTERM_AUTOQUANT_DAILY_RUNS`` (default 25) caps runs per user per UTC day, counted
from AutoQuant's own submission ledger (so it holds on the local backend too), so an always-on
deployment cannot run away with compute or model spend. Sweeps and the API both pass through it.

Mode cap. ``QUANTERM_AUTOQUANT_MODE`` (default ``shadow``) is the most a run may do: with
``shadow`` no run registers signals, whatever its config asks; set ``paper`` to allow it.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Optional

from quanterm.auth.context import owner

MODE_ORDER = ('shadow', 'paper')


class QuotaExceeded(RuntimeError):
    """The user reached the daily AutoQuant run cap."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CancelRegistry:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS autoquant_cancels (cancel_key TEXT PRIMARY KEY, job_id TEXT, requested_at TEXT)')

    def bind(self, job_id: str, cancel_key: str) -> None:
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO autoquant_cancels (cancel_key, job_id, requested_at) VALUES (?,?,NULL)', (cancel_key, job_id))

    def request(self, job_id: str) -> bool:
        """Ask the run bound to ``job_id`` to stop at its next stage boundary; False if it was never bound."""
        with self.store.connect() as db:
            cursor = db.execute('UPDATE autoquant_cancels SET requested_at=COALESCE(requested_at, ?) WHERE job_id=?', (_now(), job_id))
            return cursor.rowcount > 0

    def requested(self, cancel_key: Optional[str]) -> bool:
        if not cancel_key:
            return False
        with self.store.connect() as db:
            row = db.execute('SELECT requested_at FROM autoquant_cancels WHERE cancel_key=?', (cancel_key,)).fetchone()
        return bool(row and row[0])


def daily_cap() -> int:
    try:
        return max(0, int(os.environ.get('QUANTERM_AUTOQUANT_DAILY_RUNS', 25)))
    except ValueError:
        return 25


class RunQuota:
    """Counts submissions in its own ledger, so the cap holds on both job backends (the local
    thread pool keeps no rows in the shared ``jobs`` table)."""

    def __init__(self, store: Any, *, cap: Optional[int] = None) -> None:
        self.store = store
        self.cap = daily_cap() if cap is None else cap
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS autoquant_submissions (job_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, created_at TEXT NOT NULL)')

    def record(self, job_id: str, user: Optional[str] = None) -> None:
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO autoquant_submissions VALUES (?,?,?)', (job_id, user or owner(), _now()))

    def used_today(self, user: Optional[str] = None) -> int:
        today = datetime.now(timezone.utc).date().isoformat()
        with self.store.connect() as db:
            return db.execute('SELECT COUNT(*) FROM autoquant_submissions WHERE owner_id=? AND created_at >= ?', (user or owner(), today)).fetchone()[0]

    def check(self, user: Optional[str] = None) -> int:
        """Raise QuotaExceeded at the cap; otherwise return the runs left today (including the one about to start)."""
        used = self.used_today(user)
        if used >= self.cap:
            raise QuotaExceeded(f'daily AutoQuant run limit reached ({self.cap}); it resets at 00:00 UTC (QUANTERM_AUTOQUANT_DAILY_RUNS)')
        return self.cap - used


def submit_run(queue: Any, store: Any, body: Any) -> dict:
    """The one way to start a run (API and sweeps): validate, check quota, attach a cancel key, enqueue, bind."""
    from uuid import uuid4
    from .config import validate_request
    request = validate_request(body)
    quota = RunQuota(store)
    quota.check()
    request['cancel_key'] = uuid4().hex  # server-generated: clients cannot name another run's key
    job = queue.submit([], request)
    quota.record(job['id'])
    CancelRegistry(store).bind(job['id'], request['cancel_key'])
    return job


def effective_mode(requested: str) -> str:
    """The run's mode, capped by the deployment's QUANTERM_AUTOQUANT_MODE (default shadow)."""
    ceiling = (os.environ.get('QUANTERM_AUTOQUANT_MODE') or 'shadow').strip().lower()
    ceiling = ceiling if ceiling in MODE_ORDER else 'shadow'
    requested = requested if requested in MODE_ORDER else 'shadow'
    return MODE_ORDER[min(MODE_ORDER.index(requested), MODE_ORDER.index(ceiling))]
