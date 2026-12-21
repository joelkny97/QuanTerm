"""AutoQuant Phase 1: request validation, the stage harness, gates, tracing, the job kind and the API."""
from __future__ import annotations

from time import monotonic, sleep

import pytest

from quanterm.autoquant import PIPELINE, AutoQuantConfig, AutoQuantService, Stage, StageOutcome, validate_request, with_stage
from quanterm.autoquant.stages import STAGES
from quanterm.autoquant.tracing import RunTrace
from quanterm.storage.jobs import JobStore
from quanterm.storage.research import ResearchStore
from quanterm.tasks.kinds import AUTOQUANT, KINDS
from quanterm.tasks.worker import execute

STAGE_NAMES = [name for name, _ in PIPELINE]


@pytest.fixture(autouse=True)
def hermetic(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv('QUANTERM_BROKER_URL', raising=False)  # local thread pool, no Redis
    monkeypatch.delenv('QUANTERM_TRACING', raising=False)  # tracing off unless a test injects a client
    monkeypatch.delenv('QUANTERM_AUTOQUANT_WEBHOOK_URL', raising=False)
    monkeypatch.setenv('QUANTERM_AUTOQUANT_DIR', str(tmp_path / 'autoquant'))
    # These tests cover the run harness: every path (direct, worker, API, Celery) runs the stub stages.
    monkeypatch.setattr('quanterm.autoquant.service.default_stages', lambda: STAGES)


@pytest.fixture
def store(tmp_path) -> ResearchStore:
    return ResearchStore(tmp_path / 'autoquant.sqlite3')


def params(**overrides) -> dict:
    return {'request': validate_request({'request': 'mean reversion in megacaps', 'universe': ['aapl', 'MSFT', 'aapl'], **overrides})}


def stage(name: str, status: str = 'passed', *, raises: Exception = None, output: dict = None) -> Stage:
    gate = dict(PIPELINE)[name]

    def run(context):
        if raises is not None:
            raise raises
        return StageOutcome(status, f'{name} {status}', output=output)
    return Stage(name, gate, run)


# Request validation --------------------------------------------------------------------------

def test_request_is_normalized_with_default_budgets() -> None:
    request = validate_request({'request': '  momentum on semis ', 'universe': ['nvda', 'AMD', 'nvda']})
    assert request['request'] == 'momentum on semis' and request['universe'] == ['NVDA', 'AMD'], 'trimmed, upper-cased, de-duplicated'
    assert AutoQuantConfig.from_dict(request['config']) == AutoQuantConfig() and request['as_of'].endswith('+00:00')
    assert AutoQuantConfig(max_model_calls=2).limits().max_model_calls == 2, 'budgets feed the agent host RunLimits'


@pytest.mark.parametrize('body, message', [
    ({'request': '   '}, 'blank'),
    ({'request': 'x', 'extra': 1}, 'unknown fields'),
    ({'request': 'x', 'universe': 'AAPL'}, 'list'),
    ({'request': 'x', 'universe': ['']}, 'non-empty'),
    ({'request': 'x', 'config': {'max_model_calls': 0}}, 'between 1 and 50'),
    ({'request': 'x', 'config': {'mode': 'live'}}, 'mode must be'),
    ({'request': 'x', 'config': {'feature_universes': ['crypto']}}, 'feature_universes'),
    ({'request': 'x', 'config': {'max_tokens': 5}}, 'unknown config'),
    ({'request': 'x', 'as_of': '2026-12-14T16:00:00'}, 'timezone'),
    ([], 'JSON object'),
])
def test_invalid_requests_are_rejected(body, message) -> None:
    with pytest.raises(ValueError, match=message):
        validate_request(body)


# The stage harness ----------------------------------------------------------------------------

def test_all_stub_stages_pass_in_order_with_progress() -> None:
    calls = []
    record = AutoQuantService().run(params(), lambda value, name: calls.append((value, name)))
    assert [name for _, name in calls] == STAGE_NAMES
    assert all(0 <= value < 0.9 for value, _ in calls) and [v for v, _ in calls] == sorted(v for v, _ in calls)
    assert record['status'] == 'passed' and record['universe'] == ['AAPL', 'MSFT'] and record['ended_at']
    assert [state['status'] for state in record['stages']] == ['passed'] * len(STAGE_NAMES)
    assert all(state['started_at'] and state['ended_at'] for state in record['stages'])


def test_a_failed_gate_rejects_the_run_and_skips_later_stages() -> None:
    record = AutoQuantService(with_stage(STAGES, stage('qc_gate', 'failed'))).run(params())
    states = {state['name']: state['status'] for state in record['stages']}
    assert record['status'] == 'rejected' and record['summary'].startswith('rejected at qc_gate')
    assert states['data_pull'] == 'passed' and states['qc_gate'] == 'failed'
    assert all(states[name] == 'skipped' for name in STAGE_NAMES[2:])


def test_a_failed_work_stage_fails_the_run() -> None:
    record = AutoQuantService(with_stage(STAGES, stage('optimize', 'failed'))).run(params())
    assert record['status'] == 'failed' and record['summary'].startswith('failed at optimize')


def test_a_raising_stage_is_recorded_as_an_error_without_leaking_internals() -> None:
    shown = AutoQuantService(with_stage(STAGES, stage('stat_gate', raises=ValueError('too few observations')))).run(params())
    assert shown['status'] == 'error' and 'too few observations' in shown['summary'], 'domain errors are shown'
    hidden = AutoQuantService(with_stage(STAGES, stage('stat_gate', raises=RuntimeError('db password=hunter2')))).run(params())
    assert hidden['status'] == 'error' and 'hunter2' not in hidden['summary'] and 'worker logs' in hidden['summary']


def test_later_stages_read_earlier_outputs_and_skipped_stages_do_not_stop_the_run() -> None:
    seen = {}

    def hypothesis(context):
        seen.update(context.outputs)
        return StageOutcome('skipped', 'nothing to hypothesize')
    stages = with_stage(with_stage(STAGES, stage('feature_build', output={'features': ['z20']})), Stage('hypothesis', False, hypothesis))
    record = AutoQuantService(stages).run(params())
    assert seen == {'feature_build': {'features': ['z20']}}
    assert record['status'] == 'passed' and {s['name']: s['status'] for s in record['stages']}['hypothesis'] == 'skipped'


def test_stage_registry_rejects_unknown_and_duplicate_stages() -> None:
    with pytest.raises(ValueError, match='unknown stage'):
        with_stage(STAGES, Stage('nope', False, lambda context: StageOutcome('passed', '')))
    with pytest.raises(ValueError, match='unique'):
        AutoQuantService(STAGES + STAGES[:1])


# Tracing ---------------------------------------------------------------------------------------

class FakeClient:
    def __init__(self, fail: bool = False) -> None:
        self.events, self.flushed, self.fail = [], False, fail

    def start_as_current_span(self, *, name, **fields):
        if self.fail:
            raise RuntimeError('langfuse down')
        client = self

        class Manager:
            def __enter__(self):
                client.events.append(('start', name))
                return type('Span', (), {'update': lambda _self, **kw: client.events.append(('update', name, kw))})()

            def __exit__(self, *exc):
                client.events.append(('end', name))
                return False
        return Manager()

    def flush(self) -> None:
        self.flushed = True


def test_each_run_is_one_trace_with_a_span_per_stage() -> None:
    client = FakeClient()
    record = AutoQuantService(trace=RunTrace(client=client)).run(params())
    started = [event[1] for event in client.events if event[0] == 'start']
    assert started == ['autoquant'] + [f'stage:{name}' for name in STAGE_NAMES] and client.flushed
    assert ('update', 'autoquant', {'output': {'status': 'passed', 'summary': record['summary']}}) in client.events


def test_tracing_failures_never_fail_a_run() -> None:
    record = AutoQuantService(trace=RunTrace(client=FakeClient(fail=True))).run(params())
    assert record['status'] == 'passed'


# Job kind and worker ----------------------------------------------------------------------------

def test_job_kind_runs_on_its_own_queue_and_persists_the_record(store) -> None:
    assert KINDS['autoquant'] is AUTOQUANT and AUTOQUANT.queue == 'autoquant'
    request = params()['request']
    assert AUTOQUANT.describe(request) == {'symbol': 'AAPL,MSFT', 'strategy': 'autoquant:mean reversion in megacaps'}
    JobStore(store).create('aq1', 'autoquant', **AUTOQUANT.describe(request), params=AUTOQUANT.encode([], request))
    assert execute(store, 'aq1') == 'succeeded'
    job, record = JobStore(store).get('aq1'), AUTOQUANT.load(store, 'aq1')
    assert job['progress'] == 1.0 and JobStore(store).params('aq1') is None, 'inputs are dropped once terminal'
    assert record['status'] == 'passed' and len(record['stages']) == len(STAGE_NAMES)
    assert execute(store, 'aq1') == 'succeeded', 'a redelivered message does not rerun a finished run'


# API -------------------------------------------------------------------------------------------

def wait(client, key: str, timeout: float = 10.0) -> dict:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        body = client.get(f'/v1/autoquant/runs/{key}').json
        if body['status'] in ('succeeded', 'failed', 'cancelled'):
            return body
        sleep(0.02)
    raise AssertionError(f'run {key} did not finish')


def test_api_submits_lists_and_returns_the_run_record(store) -> None:
    from services.api import create_app
    client = create_app(store=store).test_client()
    catalog = client.get('/v1/autoquant/catalog').json
    assert [item['name'] for item in catalog['stages']] == STAGE_NAMES and catalog['backend'] == 'local'
    submitted = client.post('/v1/autoquant/runs', json={'request': 'quality factor in staples', 'universe': ['ko', 'pep']})
    assert submitted.status_code == 202 and submitted.json['kind'] == 'autoquant'
    done = wait(client, submitted.json['id'])
    assert done['status'] == 'succeeded' and done['result']['status'] == 'passed' and done['result']['universe'] == ['KO', 'PEP']
    assert [run['id'] for run in client.get('/v1/autoquant/runs').json['runs']] == [submitted.json['id']]


def test_celery_routes_runs_to_a_worker_on_the_autoquant_queue(store, monkeypatch) -> None:
    pytest.importorskip('celery')
    from celery.contrib.testing.worker import start_worker
    from quanterm.tasks import celery_app as celery_module
    from quanterm.tasks.celery_app import create_celery
    from quanterm.tasks.worker import use_store
    from services.api import create_app
    celery = create_celery('memory://')
    monkeypatch.setattr(celery_module, 'app', celery)
    monkeypatch.setenv('QUANTERM_BROKER_URL', 'memory://')
    use_store(store)
    try:
        app = create_app(store=store)
        assert app.extensions['autoquant_jobs'].backend == 'celery'
        client = app.test_client()
        # Consume only the autoquant queue, as the compose `worker-autoquant` service does (-Q autoquant).
        with start_worker(celery, pool='solo', perform_ping_check=False, shutdown_timeout=10, queues=['autoquant']):
            key = client.post('/v1/autoquant/runs', json={'request': 'carry in FX', 'universe': ['EURUSD=X']}).json['id']
            done = wait(client, key)
        assert done['status'] == 'succeeded' and done['result']['status'] == 'passed'
        assert create_app(store=store).test_client().get(f'/v1/autoquant/runs/{key}').json['status'] == 'succeeded', 'survives an API restart'
    finally:
        use_store(None)


def test_api_rejects_bad_requests_and_unknown_runs(store) -> None:
    from services.api import create_app
    client = create_app(store=store).test_client()
    assert client.post('/v1/autoquant/runs', json={'request': ''}).status_code == 400
    assert client.post('/v1/autoquant/runs', data='nope', content_type='text/plain').status_code == 400
    assert client.get('/v1/autoquant/runs/missing').status_code == 404
    assert client.post('/v1/autoquant/runs/missing/cancel').status_code == 404
