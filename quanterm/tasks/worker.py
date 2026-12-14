"""Job execution, independent of Celery so it can be tested directly."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from quanterm.storage import ResearchStore
from quanterm.storage.jobs import JobStore

from .events import EventPublisher
from .kinds import KINDS, safe_error

log = logging.getLogger(__name__)
_store: Optional[ResearchStore] = None


def default_store_path() -> str:
    return os.environ.get('DATABASE_URL') or os.environ.get('QUANTERM_DB_PATH') or str(Path(__file__).resolve().parents[2] / 'artifacts/quanterm.sqlite3')


def worker_store() -> ResearchStore:
    global _store
    if _store is None:
        _store = ResearchStore(default_store_path())
    return _store


def use_store(store: Optional[ResearchStore]) -> None:
    """Point workers at a specific store (tests and embedded workers)."""
    global _store
    _store = store


class TimeLimitExceeded(Exception):
    """A job ran past its soft time limit."""


try:  # Celery is optional for the local thread-pool deployment.
    from celery.exceptions import SoftTimeLimitExceeded as _SoftLimit
except ImportError:  # pragma: no cover
    _SoftLimit = TimeLimitExceeded


def execute(store: ResearchStore, job_id: str, publisher: Optional[EventPublisher] = None) -> str:
    """Run one queued job and persist its outcome. Returns the final status."""
    jobs = JobStore(store)
    publisher = publisher or EventPublisher()
    if not jobs.claim(job_id):
        job = jobs.get(job_id)
        return job['status'] if job else 'missing'
    record, params = jobs.get(job_id), jobs.params(job_id)
    publisher.job(record)
    kind = KINDS.get(record['kind'])

    def progress(value: float, stage: str) -> None:
        jobs.progress(job_id, value, stage)
        publisher.job(jobs.get(job_id))

    from quanterm.auth.context import acting_as, as_owner
    try:
        if kind is None or params is None:
            raise ValueError('job input is unavailable; resubmit the job')
        with acting_as(as_owner(record.get('owner_id'))):  # results belong to whoever submitted the job
            result = kind.run(params, progress, store)
            if jobs.get(job_id)['status'] != 'running':
                return jobs.get(job_id)['status']
            progress(0.9, 'saving')
            kind.complete(store, job_id, result)
        jobs.finish(job_id, 'succeeded')
    except (TimeLimitExceeded, _SoftLimit):
        jobs.finish(job_id, 'failed', 'Job exceeded its time limit.')
    except Exception as exc:
        log.exception('Job %s failed', job_id)
        jobs.finish(job_id, 'failed', safe_error(exc))
    final = jobs.get(job_id)
    publisher.job(final)
    return final['status']
