"""Celery application for QuanTerm workers.

Run a worker:   celery -A quanterm.tasks.celery_app worker -Q backtest,research,data -c 2
Run the beat:   celery -A quanterm.tasks.celery_app beat
"""
from __future__ import annotations

import os
from typing import Optional

from celery import Celery
from dotenv import load_dotenv

from .events import EventPublisher
from .worker import execute, worker_store

load_dotenv()  # repo-root .env for local dev; Docker sets credentials via compose.yaml instead

QUEUES = ('backtest', 'research', 'data', 'ml')


def broker_url() -> str:
    return os.environ.get('QUANTERM_BROKER_URL', 'redis://127.0.0.1:6379/0')


def create_celery(broker: Optional[str] = None) -> Celery:
    url = broker or broker_url()
    app = Celery('quanterm', broker=url)
    app.conf.update(
        task_serializer='json', accept_content=['json'],
        # Job state lives in the jobs table; Celery results are not stored.
        task_ignore_result=True,
        task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
        task_soft_time_limit=int(os.environ.get('QUANTERM_JOB_SOFT_LIMIT', 300)),
        task_time_limit=int(os.environ.get('QUANTERM_JOB_HARD_LIMIT', 330)),
        task_default_queue='backtest',
        broker_connection_retry_on_startup=True,
        broker_transport_options={'visibility_timeout': 3600},
        beat_schedule={'prune-job-records': {'task': 'quanterm.prune_jobs', 'schedule': 24 * 3600},
                       # Daily strategies only change after a session completes; checking every few minutes is cheap
                       # (cached history, one signal per session) and keeps latency low after each close.
                       'evaluate-live-signals': {'task': 'quanterm.evaluate_signals', 'schedule': float(os.environ.get('QUANTERM_SIGNAL_EVERY', 300))},
                       'capture-options-metrics': {'task': 'quanterm.capture_options', 'schedule': 1800.0},
                       'capture-news': {'task': 'quanterm.capture_news', 'schedule': 1800.0}},
    )
    publisher = EventPublisher(url)

    @app.task(name='quanterm.run_job')
    def run_job(job_id: str) -> str:
        return execute(worker_store(), job_id, publisher)

    @app.task(name='quanterm.evaluate_signals')
    def evaluate_signals() -> int:
        from quanterm.live.signals import LiveSignals
        from quanterm.tasks.events import EventPublisher
        from quanterm.tasks.worker import worker_store
        publisher = EventPublisher(broker_url())
        return len(LiveSignals(worker_store(), publish=publisher.publish).run_due())

    @app.task(name='quanterm.capture_options')
    def capture_options() -> int:
        from quanterm.options.service import OptionsMetricsService
        from quanterm.tasks.worker import worker_store
        return len(OptionsMetricsService(worker_store()).capture_due())

    @app.task(name='quanterm.capture_news')
    def capture_news() -> int:
        from quanterm.news.service import NewsService
        from quanterm.tasks.worker import worker_store
        return NewsService(worker_store()).capture_due()

    @app.task(name='quanterm.prune_jobs')
    def prune_jobs() -> int:
        from quanterm.storage.jobs import JobStore
        return JobStore(worker_store()).prune()

    return app


app = create_celery()
