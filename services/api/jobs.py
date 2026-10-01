"""Bounded, process-local background jobs for a lightweight research deployment.

The API remains replaceable: this local worker pool is not a durable job queue.
Use a single API process; restarting it discards the recent jobs and reports.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from threading import RLock
from typing import Any, Callable, Dict, Mapping, Optional, Sequence
from uuid import uuid4

from quanterm.research import ResearchConfig, research_backtest


class JobCapacityError(RuntimeError):
    """The bounded local job queue is full."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ResearchJobs:
    def __init__(
        self, *, max_workers: int = 2, max_inflight: int = 8, max_retained: int = 20,
        runner: Callable[..., Dict[str, Any]] = research_backtest,
        on_complete: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> None:
        if any(type(value) is not int or value < 1 for value in (max_workers, max_inflight, max_retained)):
            raise ValueError("job limits must be positive integers")
        if not max_workers <= max_inflight <= max_retained:
            raise ValueError("require max_workers <= max_inflight <= max_retained")
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="quanterm-research")
        self._lock = RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._max_inflight = max_inflight
        self._max_retained = max_retained
        self._runner = runner
        self._on_complete = on_complete
        self._closed = False

    def submit(self, rows: Sequence[Mapping[str, Any]], config: ResearchConfig) -> Dict[str, Any]:
        with self._lock:
            if self._closed:
                raise JobCapacityError("research worker is shutting down")
            active = sum(job["status"] in ("queued", "running") for job in self._jobs.values())
            if active >= self._max_inflight:
                raise JobCapacityError("research queue is full; retry after a run completes")
            while len(self._jobs) >= self._max_retained:
                oldest = next(key for key, job in self._jobs.items() if job["status"] in ("succeeded", "failed"))
                del self._jobs[oldest]
            job_id = uuid4().hex
            job = {
                "id": job_id, "status": "queued", "created_at": _now(),
                "started_at": None, "completed_at": None, "error": None,
                "symbol": config.symbol, "strategy": config.strategy,
                "result": None,
            }
            self._jobs[job_id] = job
            try:
                self._executor.submit(self._run, job_id, deepcopy(list(rows)), deepcopy(config))
            except Exception:
                del self._jobs[job_id]
                raise
            return self._summary(job)

    def _run(self, job_id: str, rows: Sequence[Mapping[str, Any]], config: ResearchConfig) -> None:
        with self._lock:
            self._jobs[job_id].update(status="running", started_at=_now())
        try:
            result = self._runner(rows, config, source="api_inline_rows")
            if self._on_complete:
                self._on_complete(job_id, result)
        except Exception as exc:
            logging.getLogger(__name__).exception("Research job %s failed", job_id)
            error = str(exc) if isinstance(exc, (ValueError, KeyError, TypeError, OverflowError)) else "Backtest failed; check the API logs."
            with self._lock:
                self._jobs[job_id].update(status="failed", error=error, completed_at=_now())
        else:
            with self._lock:
                self._jobs[job_id].update(status="succeeded", result=result, completed_at=_now())

    @staticmethod
    def _summary(job: Mapping[str, Any]) -> Dict[str, Any]:
        return {key: value for key, value in job.items() if key != "result"}

    def list(self) -> list[Dict[str, Any]]:
        with self._lock:
            return [self._summary(job) for job in reversed(tuple(self._jobs.values()))]

    def get(self, job_id: str, *, include_result: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return deepcopy(job) if include_result else self._summary(job)

    def forget(self, job_id):
        """Remove terminal cached results after a persisted report edit/delete."""
        with self._lock:
            job=self._jobs.get(job_id)
            if job and job['status'] not in ('succeeded','failed'):
                raise ValueError('cannot change a running job')
            self._jobs.pop(job_id,None)

    def shutdown(self) -> None:
        """Wait for accepted local jobs to complete before shutting down."""
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=True)
