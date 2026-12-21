"""AutoQuant Phase 2: run-scoped artifacts, the context broker and model guard, sandboxes and their teardown."""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from quanterm.agents import AgentRequest, AgentResult, BaseLLMProvider, BaseToolProvider, BaseWorkflow, LLMRequest, LLMResponse, WorkflowAgentService
from quanterm.autoquant import (ArtifactStore, AutoQuantService, ContextBroker, ContextError, GuardedLLMProvider, SandboxError, SandboxManager,
                                Stage, StageOutcome, validate_request, with_stage)
from quanterm.autoquant.artifacts import prune
from quanterm.autoquant.context import check_request
from quanterm.autoquant.stages import STAGES
from quanterm.storage.research import ResearchStore


@pytest.fixture(autouse=True)
def hermetic(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv('QUANTERM_AUTOQUANT_DIR', str(tmp_path / 'autoquant'))
    monkeypatch.delenv('QUANTERM_TRACING', raising=False)


def store_for(tmp_path) -> ArtifactStore:
    return ArtifactStore(uuid4().hex, root=tmp_path / 'aq')


def prices(rows: int = 50, columns: int = 1) -> pd.DataFrame:
    index = pd.date_range('2026-01-01', periods=rows, freq='B', tz='UTC')
    data = {('close' if i == 0 else f'f{i}'): np.linspace(100, 110, rows) + i for i in range(columns)}
    frame = pd.DataFrame(data, index=index)
    frame.iloc[3, 0] = np.nan
    return frame


# Artifacts ---------------------------------------------------------------------------------------

def test_frames_round_trip_with_schema_stats_and_checksum(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    frame = prices()
    handle = artifacts.put(frame, 'prices')
    assert handle.id == f'{artifacts.run_id}:prices' and handle.kind == 'frame' and handle.shape == (50, 1) and handle.schema == {'close': 'float64'}
    close = handle.stats['columns']['close']
    assert close['count'] == 50 and close['missing_ratio'] == pytest.approx(0.02) and close['min'] == 100 and close['max'] == 110
    assert handle.stats['index']['start'].startswith('2026-01-01') and handle.stats['index']['tz'] == 'UTC'
    pd.testing.assert_frame_equal(artifacts.open('prices'), frame, check_freq=False)
    assert [h.name for h in artifacts.list()] == ['prices'] and artifacts.get(handle.id) == handle == artifacts.get(handle)


def test_other_value_kinds_and_safe_formats(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    assert artifacts.put(pd.Series([1.0, 2.0], name='ret'), 'series').schema == {'ret': 'float64'}
    array = artifacts.put(np.arange(12.0).reshape(4, 3), 'matrix')
    assert array.kind == 'array' and array.shape == (4, 3) and artifacts.open('matrix').sum() == 66
    meta = artifacts.put({'b': 1, 'a': [1, 2]}, 'meta')
    assert meta.kind == 'json' and meta.stats['keys'] == ['b', 'a'] and artifacts.open('meta') == {'b': 1, 'a': [1, 2]}
    assert artifacts.put(b'\x00\x01', 'blob').kind == 'bytes' and artifacts.sample('blob') is None
    with pytest.raises(ValueError, match='object arrays'):
        artifacts.put(np.array([object()]), 'objects')
    with pytest.raises(TypeError, match='cannot store'):
        artifacts.put(object(), 'thing')


@pytest.mark.parametrize('name', ['../escape', 'Upper', '', 'a/b', 'x' * 65])
def test_artifact_names_cannot_escape_or_collide(tmp_path, name) -> None:
    artifacts = store_for(tmp_path)
    with pytest.raises(ValueError, match='artifact names'):
        artifacts.put({'x': 1}, name)


def test_artifacts_are_write_once_tamper_evident_and_run_scoped(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    handle = artifacts.put(prices(), 'prices')
    with pytest.raises(ValueError, match='write-once'):
        artifacts.put(prices(), 'prices')
    (artifacts.directory / handle.file).write_bytes(b'tampered')
    with pytest.raises(ValueError, match='checksum'):
        artifacts.open('prices')
    other = ArtifactStore(uuid4().hex, root=tmp_path / 'aq')
    with pytest.raises(PermissionError, match='another run'):
        other.open(handle)
    with pytest.raises(KeyError):
        artifacts.get('missing')
    with pytest.raises(ValueError, match='hex'):
        ArtifactStore('../etc', root=tmp_path)


def test_samples_are_small_deterministic_and_json_safe(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    artifacts.put(prices(), 'prices')
    sample = artifacts.sample('prices', 5)
    assert len(sample) == 5 and sample == artifacts.sample('prices', 5)
    # Evenly spaced over 50 rows: 0, 12.25, 24.5, 36.75, 49 → rounded half-to-even.
    assert [row['_index'][:10] for row in sample] == [d.date().isoformat() for d in prices().index[[0, 12, 24, 37, 49]]]
    json.dumps(sample, allow_nan=False)
    artifacts.put(np.zeros(3), 'zeros')
    assert artifacts.sample('zeros', 2) == [0.0, 0.0]


def test_pulled_files_are_validated(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    with pytest.raises(ValueError, match='not a valid frame'):
        artifacts.put_file(b'not parquet', 'bad.parquet')
    import io
    buffer = io.BytesIO()
    prices().to_parquet(buffer)
    assert artifacts.put_file(buffer.getvalue(), 'good.parquet').name == 'good'


def test_prune_removes_only_old_runs(tmp_path) -> None:
    root = tmp_path / 'aq'
    old, new = ArtifactStore(uuid4().hex, root=root), ArtifactStore(uuid4().hex, root=root)
    old.put({'a': 1}, 'x')
    new.put({'a': 1}, 'x')
    stale = time.time() - 40 * 86400
    os.utime(old.directory, (stale, stale))
    (root / 'not-a-run').mkdir()
    assert prune(root=root, keep_days=30) == 1 and not old.directory.exists() and new.directory.exists() and (root / 'not-a-run').exists()


def test_prune_runs_daily_on_the_autoquant_worker() -> None:
    pytest.importorskip('celery')
    from quanterm.tasks.celery_app import create_celery
    app = create_celery('memory://')
    entry = app.conf.beat_schedule['prune-autoquant-artifacts']
    assert entry['task'] == 'quanterm.prune_autoquant' and entry['options'] == {'queue': 'autoquant'}
    assert 'quanterm.prune_autoquant' in app.tasks


# Context broker ------------------------------------------------------------------------------------

def find_raw(value) -> bool:
    if isinstance(value, (pd.DataFrame, pd.Series, np.ndarray)):
        return True
    if isinstance(value, dict):
        return any(find_raw(item) for item in value.values())
    if isinstance(value, list):
        return any(find_raw(item) for item in value)
    return False


def test_raw_frames_become_artifact_summaries_with_a_sample(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    built = ContextBroker(budget_tokens=4000, artifacts=artifacts).build({'question': 'is it mean reverting?', 'prices': prices(200)})
    summary = built.context['prices']
    assert summary['artifact'] in built.artifacts and summary['shape'] == [200, 1] and len(summary['sample']) == 5
    assert not find_raw(built.context) and built.tokens <= built.budget and 'raw values stored as artifacts (1)' in built.dropped
    json.dumps(built.context, allow_nan=False)
    assert artifacts.get(summary['artifact']).shape == (200, 1), 'the full frame stays in the store'


def test_existing_handles_are_summarized_not_reloaded_into_the_context(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    handle = artifacts.put(prices(), 'prices')
    built = ContextBroker(budget_tokens=4000, artifacts=artifacts, sample_rows=0).build({'data': handle})
    assert built.context['data'] == handle.summary() and built.artifacts == ()


def test_raw_data_without_a_store_and_unknown_types_fail_closed() -> None:
    broker = ContextBroker(budget_tokens=4000)
    for bad in (prices(), np.zeros(3), object(), {1, 2}, Decimal('1.5')):
        with pytest.raises(ContextError):
            broker.build({'value': bad})
    with pytest.raises(ContextError, match='object'):
        broker.build(['not', 'a', 'mapping'])


def test_scalars_are_made_json_safe() -> None:
    built = ContextBroker(budget_tokens=4000).build({'n': np.int64(3), 'x': np.float64('nan'), 'ok': np.bool_(True), 'at': pd.Timestamp('2026-12-15', tz='UTC')})
    assert built.context == {'n': 3, 'x': None, 'ok': True, 'at': '2026-12-15T00:00:00+00:00'}


def test_long_text_and_lists_are_truncated_and_recorded() -> None:
    built = ContextBroker(budget_tokens=4000, max_string_chars=500, max_list_items=10).build({'notes': 'x' * 5000, 'items': list(range(100))})
    assert len(built.context['notes']) < 600 and built.context['items'][:10] == list(range(10)) and 'more items omitted' in built.context['items'][-1]
    assert 'strings truncated (1)' in built.dropped and 'lists truncated (1)' in built.dropped


def test_over_budget_contexts_are_reduced_in_order_then_rejected(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    wide = prices(100, columns=40)
    built = ContextBroker(budget_tokens=900, artifacts=artifacts).build({'features': wide})
    assert built.tokens <= 900 and built.dropped[1] == 'artifact samples removed'
    assert any(step.startswith('artifact statistics trimmed') for step in built.dropped)
    assert 'sample' not in built.context['features'] and built.context['features']['stats']['columns_truncated'] > 0
    with pytest.raises(ContextError, match='budget'):
        ContextBroker(budget_tokens=20, artifacts=store_for(tmp_path)).build({'features': wide})
    with pytest.raises(ContextError, match='whole context budget'):
        ContextBroker(budget_tokens=100).build({'a': 1}, reserve_tokens=100)


def test_retrieved_references_are_top_k_and_bounded() -> None:
    calls = []

    def retriever(query, k):
        calls.append((query, k))
        return [{'text': 'filing text ' * 400, 'source': f'10-K #{i}'} for i in range(10)]
    built = ContextBroker(budget_tokens=4000, retriever=retriever, top_k=2, max_string_chars=300).build({'q': 'margins'}, query='gross margin trend')
    assert calls == [('gross margin trend', 2)] and [ref['source'] for ref in built.context['references']] == ['10-K #0', '10-K #1']
    assert all(len(ref['text']) < 400 for ref in built.context['references'])
    with pytest.raises(ContextError, match='reserved'):
        ContextBroker(budget_tokens=4000, retriever=retriever).build({'references': []}, query='x')


# The model guard: the single choke point ------------------------------------------------------------

class CountingModel(BaseLLMProvider):
    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text='ok', model='counting')


class NoTools(BaseToolProvider):
    async def call(self, name, arguments, *, as_of):
        raise AssertionError('no tools in this test')


class OneCall(BaseWorkflow):
    def __init__(self, context) -> None:
        self.context = context

    async def run(self, request: AgentRequest, runtime) -> AgentResult:
        response = await runtime.complete(LLMRequest(instruction='summarize the evidence', context=self.context))
        return AgentResult(summary=response.text)


def run_host(model, context, budget=500):
    host = WorkflowAgentService(model=GuardedLLMProvider(model, max_context_tokens=budget), tools=NoTools(), workflows={'w': OneCall(context)})
    return asyncio.run(host.run(AgentRequest(workflow='w', prompt='p', as_of=datetime.now(timezone.utc))))


def test_the_guard_blocks_raw_or_oversized_contexts_before_any_model_call(tmp_path) -> None:
    model = CountingModel()
    with pytest.raises(ContextError, match='raw DataFrame'):
        run_host(model, {'prices': prices()})
    with pytest.raises(ContextError, match='budget'):
        run_host(model, {'notes': 'x' * 10_000})
    with pytest.raises(ContextError, match='not a finite number'):
        run_host(model, {'x': float('nan')})
    assert model.calls == 0, 'nothing reached the model'
    built = ContextBroker(budget_tokens=400, artifacts=store_for(tmp_path)).build({'prices': prices()}, reserve_tokens=20)
    assert run_host(model, built.context).summary == 'ok' and model.calls == 1, 'broker-built contexts pass the guard'
    assert check_request(built.request('summarize'), max_context_tokens=500) <= 500


# Sandboxes ----------------------------------------------------------------------------------------

class FakeJupyter:
    """In-memory stand-in for JupyterClient: files under folders, kernels, scripted cell results."""

    def __init__(self, folder: str = 'users/local', handler=None) -> None:
        self.folder, self.files, self.kernels, self.shutdowns, self.cells = folder, {}, [], [], []
        self.handler = handler or (lambda client, code: {'status': 'ok', 'outputs': [{'output_type': 'stream', 'text': 'done\n'}]})

    def _in(self, path):
        return f'{self.folder}/{path}'.strip('/')

    def start_kernel(self, name=None):
        self.kernels.append(self.folder)
        return {'id': f'k{len(self.kernels)}'}

    def execute(self, kernel_id, code, *, timeout=None, stop=lambda: False):
        self.cells.append((kernel_id, code, timeout))
        return self.handler(self, code)

    def put_file(self, path, data):
        self.files[self._in(path)] = data

    def get_file(self, path):
        return self.files[self._in(path)]

    def shutdown(self, kernel_id):
        self.shutdowns.append(kernel_id)


def test_sandbox_runs_in_the_run_folder_and_moves_data_only_through_artifacts(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    artifacts.put(prices(), 'prices')
    fake = FakeJupyter()

    def handler(client, code):
        if 'derive' in code:
            import io
            buffer = io.BytesIO()
            prices().pct_change(fill_method=None).to_parquet(buffer)
            client.put_file('returns.parquet', buffer.getvalue())
        if 'warn' in code:
            return {'status': 'ok', 'outputs': [{'output_type': 'stream', 'name': 'stdout', 'text': '42\n'},
                                                {'output_type': 'stream', 'name': 'stderr', 'text': 'FutureWarning: soon\n'}]}
        if 'boom' in code:
            return {'status': 'error', 'outputs': [{'output_type': 'error', 'ename': 'ZeroDivisionError', 'evalue': 'division by zero'}]}
        return {'status': 'ok', 'outputs': [{'output_type': 'stream', 'text': 'y' * 10_000}]}
    fake.handler = handler
    manager = SandboxManager(runtime='t-folder', clients=lambda runtime: fake, cell_timeout=42)
    with manager.session(artifacts.run_id, artifacts) as sandbox:
        assert fake.folder == f'users/local/autoquant/{artifacts.run_id}', 'each run works in its own folder'
        assert sandbox.push('prices') == 'prices.parquet' and f'{fake.folder}/prices.parquet' in fake.files
        out = sandbox.execute('derive')
        assert out['status'] == 'ok' and len(out['stdout']) < 4100, 'cell output is clipped'
        assert fake.cells[0][2] == 42, 'the configured cell timeout applies'
        handle = sandbox.pull('returns.parquet', 'returns')
        assert handle.run_id == artifacts.run_id and handle.shape == (50, 1)
        warned = sandbox.execute('warn')
        assert warned['stdout'] == '42\n' and warned['stderr'] == 'FutureWarning: soon\n', 'warnings never pollute stdout'
        assert sandbox.execute('boom')['error'] == 'ZeroDivisionError: division by zero'
        with pytest.raises(SandboxError, match='division by zero'):
            sandbox.execute('boom', check=True)
    assert fake.shutdowns == ['k1'] and len(fake.kernels) == 1, 'one kernel per run, shut down afterwards'


def test_sandbox_capacity_is_bounded_per_runtime(tmp_path) -> None:
    artifacts = store_for(tmp_path)
    manager = SandboxManager(runtime=f't-cap-{uuid4().hex[:6]}', clients=lambda runtime: FakeJupyter(), max_active=1, wait_seconds=0.05)
    with manager.session(artifacts.run_id, artifacts):
        with pytest.raises(SandboxError, match='busy'):
            with manager.session(artifacts.run_id, artifacts):
                pass
    with manager.session(artifacts.run_id, artifacts):
        pass  # released after use


def test_sandboxes_only_use_the_submitting_users_runtimes(tmp_path) -> None:
    from quanterm.notebook.service import NotebookService

    class StubLocal:
        def address(self):
            return 'http://127.0.0.1:9/', 'tok'
    notebooks = NotebookService(ResearchStore(tmp_path / 'nb.sqlite3'), local=StubLocal())
    assert notebooks.client_for('local').folder == 'users/local'
    with pytest.raises(KeyError):
        notebooks.client_for('someone-elses-runtime')
    manager = SandboxManager(runtime='someone-elses-runtime', notebooks=notebooks)
    with pytest.raises(SandboxError, match='not one of yours'):
        with manager.session(uuid4().hex, store_for(tmp_path)):
            pass


def test_real_local_jupyter_sandbox_round_trip(tmp_path, monkeypatch) -> None:
    pytest.importorskip('jupyter_server')
    pytest.importorskip('ipykernel')
    from quanterm.notebook.local import LocalServer
    from quanterm.notebook.service import NotebookService
    monkeypatch.setenv('QUANTERM_NOTEBOOK_DIR', str(tmp_path / 'work'))
    notebooks = NotebookService(ResearchStore(tmp_path / 'nb.sqlite3'), local=LocalServer())
    artifacts = store_for(tmp_path)
    artifacts.put(prices(), 'prices')
    try:
        with SandboxManager(runtime='local', notebooks=notebooks, cell_timeout=120).session(artifacts.run_id, artifacts) as sandbox:
            sandbox.push('prices')
            out = sandbox.execute("import pandas as pd\nf = pd.read_parquet('prices.parquet')\nf['ret'] = f['close'].pct_change(fill_method=None)\n"
                                  "f.to_parquet('returns.parquet')\nprint(len(f))", check=True)
            assert out['stdout'].strip() == '50'
            handle = sandbox.pull('returns.parquet', 'returns')
    finally:
        notebooks.local.stop()
    assert handle.shape == (50, 2) and handle.schema['ret'] == 'float64'
    assert artifacts.open('returns')['ret'].iloc[1] == pytest.approx(prices()['close'].pct_change(fill_method=None).iloc[1])
    assert (tmp_path / 'work' / 'users' / 'local' / 'autoquant' / artifacts.run_id / 'returns.parquet').exists()


# Orchestrator integration ------------------------------------------------------------------------------

def params() -> dict:
    return {'request': validate_request({'request': 'test the harness', 'universe': ['AAPL']})}


def test_stages_store_artifacts_and_the_record_keeps_only_their_metadata(tmp_path) -> None:
    def data_pull(context):
        handle = context.artifacts.put(prices(), 'prices')
        built = context.broker().build({'prices': handle})
        return StageOutcome('passed', f'{built.tokens} context tokens', output={'prices': handle.id}, artifacts=(handle.id,))
    record = AutoQuantService(with_stage(STAGES, Stage('data_pull', False, data_pull)), artifact_root=tmp_path / 'aq').run(params())
    assert record['status'] == 'passed' and len(record['run_id']) == 32 and record['version'] == 4
    assert [item['name'] for item in record['artifacts']] == ['prices'] and 'sample' not in record['artifacts'][0]
    assert record['stages'][0]['artifacts'] == [f"{record['run_id']}:prices"]
    assert (tmp_path / 'aq' / record['run_id'] / 'prices.parquet').exists()
    assert record['sandbox'] == {'runtime': 'local', 'used': False, 'cells': 0}, 'no sandbox unless a stage asks'


def test_the_sandbox_opens_once_and_is_shut_down_even_when_a_stage_raises(tmp_path) -> None:
    fake = FakeJupyter()
    manager = SandboxManager(runtime='t-teardown', clients=lambda runtime: fake)

    def explore(context):
        context.sandbox().execute('print(1)')
        context.sandbox().execute('print(2)')
        return StageOutcome('passed', 'explored')

    def crash(context):
        context.sandbox().execute('print(3)')
        raise RuntimeError('kernel side effect went wrong')
    stages = with_stage(with_stage(STAGES, Stage('feature_build', False, explore)), Stage('hypothesis', False, crash))
    record = AutoQuantService(stages, artifact_root=tmp_path / 'aq', sandboxes=manager).run(params())
    assert record['status'] == 'error' and record['sandbox'] == {'runtime': 'local', 'used': True, 'cells': 3}
    assert len(fake.kernels) == 1 and fake.shutdowns == ['k1']


def test_stub_runs_leave_no_artifact_folder(tmp_path) -> None:
    record = AutoQuantService(STAGES, artifact_root=tmp_path / 'aq').run(params())
    assert record['status'] == 'passed' and record['artifacts'] == [] and not (tmp_path / 'aq').exists()
