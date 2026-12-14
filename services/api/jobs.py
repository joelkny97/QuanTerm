"""Background job queues behind one interface.

`ResearchJobs` is a bounded, process-local thread pool for lightweight and test
deployments: restarting the API discards its queued jobs and cached results.
`CeleryJobs` persists job records in the research store and executes them on
Celery workers, so queued and finished jobs survive API restarts.
"""
from __future__ import annotations

import logging
import os
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Callable, Dict, Mapping, Optional, Protocol, Sequence
from uuid import uuid4

from quanterm.research import research_backtest
from quanterm.auth.context import carry, owner
from quanterm.tasks.kinds import KINDS, safe_error


class JobCapacityError(RuntimeError):
    """The job queue is full or unavailable."""


class JobQueue(Protocol):
    backend: str

    def submit(self, rows: Sequence[Mapping[str, Any]], config: Any) -> Dict[str, Any]: ...
    def list(self) -> list[Dict[str, Any]]: ...
    def get(self, job_id: str, *, include_result: bool = False) -> Optional[Dict[str, Any]]: ...
    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]: ...
    def forget(self, job_id: str) -> None: ...
    def shutdown(self) -> None: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ResearchJobs:
    backend = 'local'

    def __init__(
        self, *, max_workers: int = 2, max_inflight: int = 8, max_retained: int = 20,
        runner: Callable[..., Dict[str, Any]] = research_backtest,
        on_complete: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        kind: str = 'research',
        describe: Optional[Callable[[Any], Dict[str, str]]] = None,
    ) -> None:
        if any(type(value) is not int or value < 1 for value in (max_workers, max_inflight, max_retained)):
            raise ValueError("job limits must be positive integers")
        if not max_workers <= max_inflight <= max_retained:
            raise ValueError("require max_workers <= max_inflight <= max_retained")
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=f"quanterm-{kind}")
        self._lock = RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._futures: Dict[str, Future] = {}
        self._max_inflight = max_inflight
        self._max_retained = max_retained
        self._runner = runner
        self._on_complete = on_complete
        self._kind = kind
        self._describe = describe or (lambda config: {'symbol': config.symbol, 'strategy': config.strategy})
        self._closed = False

    def submit(self, rows: Sequence[Mapping[str, Any]], config: Any) -> Dict[str, Any]:
        with self._lock:
            if self._closed:
                raise JobCapacityError("research worker is shutting down")
            active = sum(job["status"] in ("queued", "running") for job in self._jobs.values())
            if active >= self._max_inflight:
                raise JobCapacityError("research queue is full; retry after a run completes")
            while len(self._jobs) >= self._max_retained:
                oldest = next(key for key, job in self._jobs.items() if job["status"] not in ("queued", "running"))
                del self._jobs[oldest]
                self._futures.pop(oldest, None)
            job_id = uuid4().hex
            job = {
                "id": job_id, "kind": self._kind, "status": "queued", "created_at": _now(),
                "started_at": None, "completed_at": None, "error": None,
                **self._describe(config),
                "progress": 0.0, "stage": "queued", "result": None, "owner_id": owner(),
            }
            self._jobs[job_id] = job
            try:
                self._futures[job_id] = self._executor.submit(carry(self._run), job_id, deepcopy(list(rows)), deepcopy(config))  # runs as the submitting user
            except Exception:
                del self._jobs[job_id]
                raise
            return self._summary(job)

    def _run(self, job_id: str, rows: Sequence[Mapping[str, Any]], config: Any) -> None:
        with self._lock:
            self._jobs[job_id].update(status="running", stage="running", started_at=_now())
        try:
            result = self._runner(rows, config, source="api_inline_rows")
            if self._on_complete:
                self._on_complete(job_id, result)
        except Exception as exc:
            logging.getLogger(__name__).exception("Research job %s failed", job_id)
            with self._lock:
                self._jobs[job_id].update(status="failed", stage="failed", error=safe_error(exc), completed_at=_now())
        else:
            with self._lock:
                self._jobs[job_id].update(status="succeeded", stage="succeeded", progress=1.0, result=result, completed_at=_now())

    @staticmethod
    def _summary(job: Mapping[str, Any]) -> Dict[str, Any]:
        return {key: value for key, value in job.items() if key != "result"}

    def list(self) -> list[Dict[str, Any]]:
        with self._lock:
            return [self._summary(job) for job in reversed(tuple(self._jobs.values())) if job.get('owner_id') == owner()]

    def get(self, job_id: str, *, include_result: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get('owner_id') != owner():
                return None
            return deepcopy(job) if include_result else self._summary(job)

    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Cancel a queued job. Running local jobs cannot be interrupted."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get('owner_id') != owner():
                return None
            if job["status"] == "running":
                raise ValueError("running jobs cannot be cancelled in the local queue")
            future = self._futures.get(job_id)
            if job["status"] == "queued" and future is not None and future.cancel():
                job.update(status="cancelled", stage="cancelled", error="Cancelled by request.", completed_at=_now())
            return self._summary(job)

    def forget(self, job_id: str) -> None:
        """Remove terminal cached results after a persisted report edit/delete."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.get('owner_id') != owner():
                return
            if job and job['status'] in ('queued', 'running'):
                raise ValueError('cannot change a running job')
            self._jobs.pop(job_id, None)
            self._futures.pop(job_id, None)

    def shutdown(self) -> None:
        """Wait for accepted local jobs to complete before shutting down."""
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=True)


class CeleryJobs:
    """Durable jobs executed by Celery workers. Inputs and status live in the jobs table."""
    backend = 'celery'

    def __init__(self, store: Any, kind: str, *, celery: Any = None, publisher: Any = None, max_inflight: int = 16, max_retained: int = 20) -> None:
        from quanterm.storage.jobs import JobStore
        from quanterm.tasks.events import EventPublisher
        if celery is None:
            from quanterm.tasks.celery_app import app as celery
        self._store, self._records, self._kind = store, JobStore(store), KINDS[kind]
        self._celery = celery
        self._publisher = publisher or EventPublisher(celery.conf.broker_url)
        self._max_inflight, self._max_retained = max_inflight, max_retained

    def submit(self, rows: Sequence[Mapping[str, Any]], config: Any) -> Dict[str, Any]:
        if self._records.active_count(self._kind.name) >= self._max_inflight:
            raise JobCapacityError("job queue is full; retry after a run completes")
        job_id = uuid4().hex
        job = self._records.create(job_id, self._kind.name, **self._kind.describe(config), params=self._kind.encode(rows, config))
        try:
            self._celery.send_task('quanterm.run_job', args=[job_id], task_id=job_id, queue=self._kind.queue)
        except Exception as exc:
            logging.getLogger(__name__).exception("Unable to enqueue job %s", job_id)
            self._records.finish(job_id, 'failed', 'Job queue unavailable; check that Redis and a worker are running.')
            raise JobCapacityError("job queue unavailable; check that Redis and a worker are running") from exc
        self._publisher.job(job)
        return job

    def list(self) -> list[Dict[str, Any]]:
        return self._records.list(self._kind.name, self._max_retained)

    def get(self, job_id: str, *, include_result: bool = False) -> Optional[Dict[str, Any]]:
        job = self._records.get(job_id)
        if job is None or job['kind'] != self._kind.name or job.get('owner_id') != owner():
            return None
        if include_result:
            job['result'] = self._kind.load(self._store, job_id) if job['status'] == 'succeeded' else None
        return job

    def cancel(self, job_id: str) -> Optional[Dict[str, Any]]:
        if self.get(job_id) is None:
            return None
        if self._records.cancel(job_id):
            # Queued tasks are skipped; a running task finishes but its result is discarded.
            self._celery.control.revoke(job_id)
        job = self.get(job_id)
        self._publisher.job(job)
        return job

    def forget(self, job_id: str) -> None:
        if self.get(job_id) is not None:
            self._records.delete(job_id)

    def shutdown(self) -> None:
        """Workers run out of process; nothing to drain here."""


def make_jobs(store: Any, kind: str, **local: Any) -> JobQueue:
    """Celery-backed jobs when QUANTERM_BROKER_URL is set, otherwise the local thread pool.

    Without an explicit runner, the local pool runs the job kind's own definition.
    """
    if os.environ.get('QUANTERM_BROKER_URL'):
        return CeleryJobs(store, kind)
    if 'runner' not in local:
        spec = KINDS[kind]
        local.update(runner=lambda rows, config, **_: spec.run(spec.encode(rows, config), lambda *_: None, store),
                     on_complete=lambda key, result: spec.complete(store, key, result), describe=spec.describe)
    return ResearchJobs(kind=kind, **local)


def _redact(url: str) -> str:
    from urllib.parse import urlsplit, urlunsplit
    parts = urlsplit(url)
    if parts.password:
        parts = parts._replace(netloc=f"{parts.username or ''}:***@{parts.hostname}{f':{parts.port}' if parts.port else ''}")
    return urlunsplit(parts)


def worker_status(backend: str, celery: Any = None) -> Dict[str, Any]:
    """Worker health for the settings screen. Inspection is bounded to one second."""
    if backend != 'celery':
        return {'backend': 'local', 'broker': None, 'reachable': True,
                'workers': [{'name': 'api-process', 'queues': ['research', 'paper'], 'active': None}]}
    if celery is None:
        from quanterm.tasks.celery_app import app as celery
    status: Dict[str, Any] = {'backend': 'celery', 'broker': _redact(str(celery.conf.broker_url)), 'reachable': False, 'workers': []}
    try:
        inspect = celery.control.inspect(timeout=1.0)
        queues, active = inspect.active_queues() or {}, inspect.active() or {}
    except Exception:
        logging.getLogger(__name__).warning("Unable to inspect Celery workers", exc_info=True)
        return status
    status['reachable'] = True
    status['workers'] = [{'name': name, 'queues': sorted(q['name'] for q in items), 'active': len(active.get(name, []))} for name, items in sorted(queues.items())]
    return status
