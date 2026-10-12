"""Durable job records, worker execution and a real Celery round trip on the in-memory broker."""
from dataclasses import asdict
from time import monotonic, sleep
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip('celery')
from celery.contrib.testing.worker import start_worker

from quanterm.research import ResearchConfig, research_backtest
from quanterm.storage.jobs import JobStore
from quanterm.storage.research import ResearchStore
from quanterm.tasks import celery_app as celery_module
from quanterm.tasks.celery_app import create_celery
from quanterm.tasks.kinds import RESEARCH
from quanterm.tasks.worker import execute, use_store
from services.api import create_app
from services.api.jobs import CeleryJobs, JobCapacityError, ResearchJobs, worker_status
from tests.test_paper_backtest import fixture


@pytest.fixture
def store(tmp_path) -> ResearchStore:
    return ResearchStore(tmp_path / 'jobs.sqlite3')


def research_job(store, rows, **config) -> str:
    cfg = ResearchConfig('TEST', fast=1, slow=2, **config)
    JobStore(store).create('job1', 'research', 'TEST', cfg.strategy, RESEARCH.encode(rows, cfg))
    return 'job1'


def test_job_records_follow_the_lifecycle(store, daily_rows) -> None:
    records = JobStore(store)
    key = research_job(store, daily_rows)
    assert records.get(key)['status'] == 'queued'
    assert records.active_count('research') == 1
    with pytest.raises(ValueError, match='running'):
        records.delete(key)
    assert records.claim(key)
    records.progress(key, 2.0, 'simulating')
    assert records.get(key)['progress'] == 1.0
    assert records.finish(key, 'succeeded')
    assert records.params(key) is None, 'inputs are dropped once the job is terminal'
    assert not records.cancel(key), 'terminal jobs cannot be cancelled'
    assert not records.claim(key)
    records.delete(key)
    assert records.get(key) is None


def test_execute_saves_report_and_surfaces_safe_errors(store, daily_rows) -> None:
    key = research_job(store, daily_rows)
    assert execute(store, key) == 'succeeded'
    expected = research_backtest(daily_rows, ResearchConfig('TEST', fast=1, slow=2), source='api_inline_rows')
    assert RESEARCH.load(store, key) == expected
    assert execute(store, key) == 'succeeded', 'redelivered messages do not rerun finished jobs'
    records = JobStore(store)
    records.create('bad', 'research', 'TEST', 'x', {'rows': daily_rows, 'config': {'symbol': 'TEST', 'fast': 5, 'slow': 2}})
    assert execute(store, 'bad') == 'failed'
    assert records.get('bad')['error']
    records.create('gone', 'research', 'TEST', 'x', {'rows': daily_rows, 'config': {'symbol': 'TEST'}})
    records.cancel('gone')
    assert execute(store, 'gone') == 'cancelled'
    assert RESEARCH.load(store, 'gone') is None


@pytest.fixture
def celery(store, monkeypatch):
    app = create_celery('memory://')
    monkeypatch.setattr(celery_module, 'app', app)
    use_store(store)
    yield app
    use_store(None)


def wait(client, path: str) -> dict[str, Any]:
    deadline = monotonic() + 10
    while monotonic() < deadline:
        job = client.get(path).json
        if job['status'] in ('succeeded', 'failed', 'cancelled'):
            return job
        sleep(.05)
    pytest.fail('job did not finish')


def test_celery_jobs_survive_api_restart(store, celery, daily_rows, monkeypatch) -> None:
    monkeypatch.setenv('QUANTERM_BROKER_URL', 'memory://')
    app = create_app(store=store)
    assert app.extensions['research_jobs'].backend == 'celery'
    client = app.test_client()
    config = dict(symbol='TEST', fast=1, slow=2)
    with start_worker(celery, pool='solo', perform_ping_check=False, shutdown_timeout=10):
        response = client.post('/v1/backtests/jobs', json=dict(rows=daily_rows, config=config))
        assert response.status_code == 202
        key = response.json['id']
        assert wait(client, f'/v1/jobs/{key}')['status'] == 'succeeded'

        book, ids, data = fixture()
        created = client.post('/v1/portfolio-books', json={'name': 'Celery', 'cash': 10000}).json
        route = f"/v1/portfolio-books/{created['id']}"
        created = client.post(route + '/instruments', json={'kind': 'stock', 'symbol': 'AAA'}).json
        instrument = created['instruments'][0]['id']
        client.post(route + '/orders', json={'instrument_id': instrument, 'side': 'buy', 'type': 'market', 'quantity': 2})
        dataset = store.save_dataset({'symbol': 'AAA', 'interval': '1d', 'backtest_ready': True, 'rows': data[ids[0]]}, source='test', kind='history')
        paper = client.post(route + '/backtests', json={'datasets': {instrument: dataset}}).json['id']
        assert wait(client, f'/v1/paper-jobs/{paper}')['status'] == 'succeeded'

    restarted = create_app(store=store).test_client()
    assert restarted.get(f'/v1/jobs/{key}').json['status'] == 'succeeded'
    assert restarted.get(f'/v1/runs/{key}').json == research_backtest(daily_rows, ResearchConfig(**config), source='api_inline_rows')
    assert len(restarted.get(f'/v1/paper-runs/{paper}').json['fills']) == 1
    activity = restarted.get('/v1/job-activity').json
    assert activity['backend'] == 'celery'
    assert {job['kind'] for job in activity['jobs']} == {'research', 'paper'}


def test_queued_celery_jobs_can_be_cancelled(store, celery, daily_rows, monkeypatch) -> None:
    monkeypatch.setenv('QUANTERM_BROKER_URL', 'memory://')
    client = create_app(store=store).test_client()
    key = client.post('/v1/backtests/jobs', json=dict(rows=daily_rows, config={'symbol': 'TEST'})).json['id']
    assert client.get(f'/v1/runs/{key}').status_code == 409
    assert client.post(f'/v1/jobs/{key}/cancel').json['status'] == 'cancelled'
    assert client.post('/v1/jobs/missing/cancel').status_code == 404
    with start_worker(celery, pool='solo', perform_ping_check=False, shutdown_timeout=10):
        sleep(.3)
    assert client.get(f'/v1/jobs/{key}').json['status'] == 'cancelled'
    assert client.get(f'/v1/runs/{key}').status_code == 409


def test_unreachable_broker_fails_fast(store, daily_rows) -> None:
    class Broken:
        conf = SimpleNamespace(broker_url='redis://user:secret@redis:6379/0')
        def send_task(self, *args, **kwargs):
            raise ConnectionError('refused')
    jobs = CeleryJobs(store, 'research', celery=Broken(), publisher=SimpleNamespace(job=lambda job: None))
    with pytest.raises(JobCapacityError, match='unavailable'):
        jobs.submit(daily_rows, ResearchConfig('TEST'))
    assert jobs.list()[0]['status'] == 'failed'
    status = worker_status('celery', celery=Broken())
    assert status['broker'] == 'redis://user:***@redis:6379/0'
    assert status['reachable'] is False


def test_local_queue_cancels_only_queued_jobs(daily_rows) -> None:
    from threading import Event
    started, release = Event(), Event()
    def runner(rows, config, **kwargs):
        started.set(); release.wait(5); return {}
    jobs = ResearchJobs(max_workers=1, max_inflight=2, max_retained=2, runner=runner)
    try:
        running = jobs.submit(daily_rows, ResearchConfig('TEST'))
        assert started.wait(5)
        queued = jobs.submit(daily_rows, ResearchConfig('TEST'))
        assert jobs.cancel(queued['id'])['status'] == 'cancelled'
        with pytest.raises(ValueError, match='cannot be cancelled'):
            jobs.cancel(running['id'])
        assert worker_status('local')['workers'][0]['name'] == 'api-process'
    finally:
        release.set(); jobs.shutdown()
