from typing import Any
from threading import Event
from time import monotonic, sleep

import pytest

from quanterm.research import ResearchConfig, research_backtest
from services.api import create_app
from services.api.jobs import JobCapacityError, ResearchJobs


def completed(jobs: ResearchJobs, job_id: str) -> dict[str, Any]:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        job = jobs.get(job_id)
        if job['status'] in ('succeeded', 'failed'):
            return job
        sleep(.01)
    pytest.fail('job did not finish')


def test_job_api_returns_reproducible_report(daily_rows: list[dict[str, Any]]) -> None:
    jobs = ResearchJobs()
    try:
        client = create_app(jobs).test_client()
        config = dict(symbol='TEST', fast=1, slow=2)
        response = client.post('/v1/backtests/jobs', json=dict(rows=daily_rows, config=config))
        assert response.status_code == 202
        job_id = response.json['id']
        assert response.headers['Location'] == '/v1/jobs/' + job_id
        assert completed(jobs, job_id)['status'] == 'succeeded'
        report = client.get('/v1/runs/' + job_id).json
        assert report == research_backtest(daily_rows, ResearchConfig(**config), source='api_inline_rows')
        assert 'result' not in client.get('/v1/jobs').json['jobs'][0]
        assert client.get('/v1/jobs/missing').status_code == 404
        assert client.get('/v1/runs/missing').status_code == 404
        assert client.post('/v1/backtests/jobs', json={}).status_code == 400
        assert client.post('/v1/backtests/jobs', data='{', content_type='application/json').is_json
    finally:
        jobs.shutdown()


def test_queue_capacity_pending_result_and_input_ownership(daily_rows: list[dict[str, Any]]) -> None:
    started, release = Event(), Event()
    def runner(rows: list[dict[str, Any]], config: ResearchConfig, **kwargs: Any) -> dict[str, Any]:
        started.set()
        assert release.wait(5)
        return {'open': rows[0]['open']}
    jobs = ResearchJobs(max_workers=1, max_inflight=1, max_retained=1, runner=runner)
    try:
        client = create_app(jobs).test_client()
        original = daily_rows[0]['open']
        job = jobs.submit(daily_rows, ResearchConfig('TEST'))
        assert started.wait(5)
        daily_rows[0]['open'] = 999
        assert client.get('/v1/runs/' + job['id']).status_code == 409
        response = client.post('/v1/backtests/jobs', json=dict(rows=daily_rows, config={'symbol': 'TEST'}))
        assert response.status_code == 503
        assert response.headers['Retry-After'] == '2'
        release.set()
        completed(jobs, job['id'])
        result = jobs.get(job['id'], include_result=True)
        assert result['result']['open'] == original
        result['result']['open'] = -1
        assert jobs.get(job['id'], include_result=True)['result']['open'] == original
        replacement = jobs.submit(daily_rows, ResearchConfig('TEST'))
        completed(jobs, replacement['id'])
        assert jobs.get(job['id']) is None
    finally:
        release.set()
        jobs.shutdown()
    with pytest.raises(JobCapacityError):
        jobs.submit(daily_rows, ResearchConfig('TEST'))


@pytest.mark.parametrize('exception, message', [(ValueError('invalid bars'), 'invalid bars'), (RuntimeError('private details'), 'Backtest failed; check the API logs.')])
def test_failed_jobs_surface_safe_errors(daily_rows: list[dict[str, Any]], exception: Exception, message: str) -> None:
    def runner(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise exception
    jobs = ResearchJobs(runner=runner)
    try:
        job = jobs.submit(daily_rows, ResearchConfig('TEST'))
        assert completed(jobs, job['id'])['error'] == message
        response = create_app(jobs).test_client().get('/v1/runs/' + job['id'])
        assert response.status_code == 409
        assert response.json['status'] == 'failed'
    finally:
        jobs.shutdown()


def test_curves_match_book_and_drawdown_metrics(daily_rows: list[dict[str, Any]]) -> None:
    from quanterm.analytics import drawdown_series
    assert drawdown_series([100, 80, 120, 90]).tolist() == pytest.approx([0, .2, 0, .25])
    report = research_backtest(daily_rows, ResearchConfig('TEST', fast=1, slow=2, initial_cash=120))
    curves = report['curves']
    assert curves['equity'] == [row['equity'] for row in report['snapshots']]
    assert len(curves['timestamps']) == len(daily_rows)
    assert max(curves['drawdown']) == report['metrics']['max_drawdown']
    assert max(curves['benchmark_drawdown']) == report['benchmark_metrics']['max_drawdown']
