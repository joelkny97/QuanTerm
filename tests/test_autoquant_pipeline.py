"""AutoQuant Phases 3–8: graph and cancellation, agents, gates, features, solver, candidates, operations and evals."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.agents import LLMResponse
from quanterm.agents.base import BaseLLMProvider
from quanterm.autoquant import AutoQuantService, Stage, StageOutcome, validate_request, with_stage
from quanterm.autoquant.evals import AS_OF, run_evals, run_synthetic, synthetic_fetch, synthetic_rows
from quanterm.autoquant.stages import STAGES
from quanterm.storage.research import ResearchStore


@pytest.fixture(autouse=True)
def hermetic(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv('QUANTERM_AUTOQUANT_DIR', str(tmp_path / 'autoquant'))
    for name in ('QUANTERM_BROKER_URL', 'QUANTERM_TRACING', 'QUANTERM_AUTOQUANT_WEBHOOK_URL', 'QUANTERM_AUTOQUANT_MODE', 'QUANTERM_AUTOQUANT_DAILY_RUNS'):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def store(tmp_path) -> ResearchStore:
    return ResearchStore(tmp_path / 'aq.sqlite3')


def frame(kind: str, seed: int = 7) -> pd.DataFrame:
    from quanterm.research.frame import frame_from_rows
    return frame_from_rows(synthetic_rows(kind, 'X', seed=seed))


class ScriptedModel(BaseLLMProvider):
    """Replies from a script, one per call; an Exception in the script is raised instead."""

    def __init__(self, *replies) -> None:
        self.replies, self.requests = list(replies), []

    async def complete(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0) if self.replies else '{}'
        if isinstance(reply, Exception):
            raise reply
        return LLMResponse(text=reply, model='scripted')


# Phase 3: graph, cancellation, agents ------------------------------------------------------------

def test_the_pipeline_runs_through_langgraph_and_stops_at_end_on_failure() -> None:
    from quanterm.autoquant import graph
    seen = []
    state = graph.run(['a', 'b', 'c'], lambda i: seen.append(i) or i == 1)
    assert seen == [0, 1] and state['stopped'] and state['completed'] == 2, 'routing to END is code, after the stopping node'
    assert graph.run(['only'], lambda i: False) == {'stopped': False, 'completed': 1}


def test_a_cancel_request_stops_the_run_at_the_next_stage_boundary(store, tmp_path) -> None:
    from quanterm.autoquant.control import CancelRegistry
    registry = CancelRegistry(store)
    registry.bind('job-1', 'key-1')
    ran = []

    def data_pull(context):
        ran.append('data_pull')
        assert registry.request('job-1')  # the owner cancels while this stage runs
        return StageOutcome('passed', 'pulled')
    request = {**validate_request({'request': 'r', 'universe': ['A']}), 'cancel_key': 'key-1'}
    record = AutoQuantService(with_stage(STAGES, Stage('data_pull', False, data_pull)), artifact_root=tmp_path / 'aq').run({'request': request}, store=store)
    assert ran == ['data_pull'] and record['status'] == 'cancelled' and record['summary'] == 'cancelled by request before qc_gate'
    assert [s['status'] for s in record['stages']] == ['passed'] + ['skipped'] * 7
    assert not registry.request('unbound-job'), 'unknown jobs are not silently "cancelled"'


def gateway(provider, **config):
    from quanterm.autoquant.agents import AgentGateway
    from quanterm.autoquant.artifacts import ArtifactStore
    from quanterm.autoquant.stages import StageContext
    from uuid import uuid4
    request = validate_request({'request': 'mean reversion in megacaps', 'universe': ['A'], 'config': config})
    context = StageContext(request=request['request'], universe=['A'], as_of=request['as_of'], config=request['config'], run_id=uuid4().hex,
                           artifacts=ArtifactStore(uuid4().hex))
    return AgentGateway(context, model_factory=lambda cfg: provider), context


OPTIONS = [{'id': 'h1', 'statement': 'Fade z-score', 'direction': 'contrarian', 'ic': -0.3, 't': -4.0, 'style_fit': True, 'universe': 'technical'},
           {'id': 'h2', 'statement': 'Follow momentum', 'direction': 'trend', 'ic': 0.2, 't': 2.5, 'style_fit': False, 'universe': 'technical'}]


def test_agents_choose_only_from_allowlists_and_log_what_happened() -> None:
    model = ScriptedModel('Sure! {"choice": "h2", "rationale": "momentum fits the request"}', '{"choice": "h9"}')
    agents, _ = gateway(model)
    assert agents.choose_hypothesis(OPTIONS, None) == {'choice': 'h2', 'rationale': 'momentum fits the request'}
    assert agents.choose_hypothesis(OPTIONS, None) is None, 'an id outside the candidates falls back to the rule'
    assert [entry['used_model'] for entry in agents.log] == [True, False] and 'fallback' in agents.log[1]['note']
    assert agents.used['model_calls'] == 2
    sent = model.requests[0]
    assert json.dumps(dict(sent.context)) and 'candidates' in sent.context, 'the model sees a broker-built JSON context'


def test_agents_respect_the_run_budget_and_stop_asking_a_broken_model() -> None:
    agents, _ = gateway(ScriptedModel('{"choice": "h1"}', '{"choice": "h1"}'), max_model_calls=1)
    assert agents.choose_hypothesis(OPTIONS, None)['choice'] == 'h1'
    assert agents.choose_hypothesis(OPTIONS, None) is None and 'budget spent' in agents.log[-1]['note']
    broken = ScriptedModel(ConnectionError('ollama is down'), '{"choice": "h1"}')
    agents, _ = gateway(broken)
    assert agents.choose_hypothesis(OPTIONS, None) is None and 'model unavailable' in agents.log[-1]['note']
    assert agents.choose_hypothesis(OPTIONS, None) is None and len(broken.requests) == 1, 'no second call to a failing model'
    off, _ = gateway(None, model='off')
    assert off.choose_hypothesis(OPTIONS, None) is None and 'no model' in off.log[-1]['note']


def test_solver_author_and_feature_scout_stay_inside_their_allowlists() -> None:
    from quanterm.autoquant.metrics import catalog
    from quanterm.autoquant.solver import default_spec, validate_spec
    agents, _ = gateway(ScriptedModel('{"objective": "sortino", "method": "scipy", "weighting": "equal"}', '{"objective": "max_profit", "method": "grid", "weighting": "equal"}'))
    spec = agents.author_solver(default_spec(48), type('C', (), {'outputs': {}})())
    assert validate_spec(spec, max_evaluations=48).method == 'scipy' and spec['objective'] == 'sortino'
    assert agents.author_solver(default_spec(48), type('C', (), {'outputs': {}})()) is None, 'unknown objectives are refused'
    palette = catalog(['technical'])
    agents, _ = gateway(ScriptedModel('{"presets": ["zscore_20", "rsi_14", "momentum_20"]}', '{"presets": ["zscore_20", "made_up", "rsi_14"]}'))
    chosen = agents.choose_features(palette, type('C', (), {'outputs': {}})())
    assert [p['name'] for p in chosen] == ['momentum_20', 'zscore_20', 'rsi_14']
    assert agents.choose_features(palette, type('C', (), {'outputs': {}})()) == palette, 'an invented preset voids the reply'


def test_the_explainer_uses_its_allowlisted_tool_and_cannot_invent_numbers() -> None:
    agents, context = gateway(ScriptedModel('The strategy earned a Sharpe of 1.42 out of sample over 312 sessions.',
                                            'The strategy earned a Sharpe of 3.7 with no drawdown.'))
    context.outputs['backtest_gate'] = {'oos_sharpe': 1.42, 'oos_days': 312}
    assert agents.explain({'summary': 'Sharpe 1.42 over 312 sessions'}) == 'The strategy earned a Sharpe of 1.42 out of sample over 312 sessions.'
    assert agents.log[-1]['tool_calls'] == 1, 'stage_output was fetched through the guarded tool path'
    assert agents.explain({'summary': 'Sharpe 1.42 over 312 sessions'}) is None and 'not in the evidence' in agents.log[-1]['note']


def test_the_langchain_adapter_and_model_off() -> None:
    from langchain_core.messages import AIMessage
    from quanterm.agents.contracts import LLMRequest
    from quanterm.autoquant.llm import LangChainProvider, default_provider

    class Chat:
        async def ainvoke(self, messages):
            self.messages = messages
            return AIMessage(content=[{'type': 'text', 'text': 'hello'}])
    chat = Chat()
    reply = asyncio.run(LangChainProvider(chat, 'fake').complete(LLMRequest(instruction='be brief', context={'a': 1})))
    assert reply.text == 'hello' and chat.messages[0].content == 'be brief' and json.loads(chat.messages[1].content) == {'a': 1}
    assert default_provider({'model': 'off'}) is None


# Phase 4: QC and statistical gates ----------------------------------------------------------------

def test_qc_flags_bad_data_and_cleansing_is_causal_and_recorded() -> None:
    from quanterm.autoquant.qc import check, cleanse
    config = validate_request({'request': 'x'})['config']
    reasons, measured = check(frame('bad_data'), 0, AS_OF, config)
    assert any('daily moves' in r for r in reasons) and any('business days' in r for r in reasons) and measured['coverage'] < 0.85
    assert check(frame('random_walk'), 0, AS_OF, config)[0] == []
    stale, _ = check(frame('random_walk'), 0, '2027-01-29T21:00:00+00:00', config)
    assert any('sessions before as_of' in r for r in stale)
    raw = pd.DataFrame({'open': 1.0, 'high': 1.0, 'low': 1.0, 'close': [10.0, np.nan, np.nan, np.nan, np.nan, -1.0, 12.0], 'volume': 1.0},
                       index=pd.date_range('2026-01-05', periods=7, freq='B', tz='UTC'))
    clean, touched = cleanse(raw, 3)
    assert clean['close'].tolist() == [10.0, 10.0, 10.0, 10.0, 12.0], 'the past close fills at most 3 sessions; never a future value'
    assert touched == {'non_positive_dropped': 1, 'closes_forward_filled': 3, 'missing_dropped': 1}


def test_stat_diagnostics_reuse_the_lab_tests_and_read_style() -> None:
    from quanterm.autoquant.stats import diagnose, variance_ratio
    reverting = diagnose(frame('mean_reverting'), 'X', 250)
    assert reverting['usable'] and reverting['style'] == 'mean_reversion' and reverting['level_adf_p'] < 0.05 and 0 < reverting['half_life'] < 20
    walk = diagnose(frame('random_walk'), 'X', 250)
    # Style evidence is informational (it never gates) and noisy on one sample; the unit root is what matters.
    assert walk['usable'] and walk['style'] != 'mean_reversion' and walk['level_adf_p'] > 0.05 and walk['returns_verdict'] == 'stationary'
    short = diagnose(frame('random_walk').iloc[:100], 'X', 250)
    assert not short['usable'] and 'need 250' in short['reasons'][0]
    assert variance_ratio(pd.Series(np.random.default_rng(1).normal(0, 0.01, 2000))) == pytest.approx(1, abs=0.1)


# Phase 5: features --------------------------------------------------------------------------------

def test_presets_are_valid_pipelines_grouped_by_universe() -> None:
    from quanterm.autoquant.metrics import PRESETS, catalog
    from quanterm.research import blocks
    assert {p['universe'] for p in PRESETS} == {'technical', 'fundamental', 'options', 'social'}
    assert all(p['universe'] == 'technical' for p in catalog(['technical'])) and len(catalog(['technical', 'social'])) == 10
    assert blocks.company_needs(next(p for p in PRESETS if p['name'] == 'dealer_gamma_norm')['pipeline'])['options'] == {'dealer_gamma_norm'}


def test_screening_never_sees_the_out_of_sample_window_and_prunes_redundancy() -> None:
    from quanterm.autoquant.features import screen
    index = pd.date_range('2020-01-01', periods=1000, freq='B', tz='UTC')
    rng = np.random.default_rng(3)
    forward = pd.Series(rng.normal(0, 0.01, 1000), index=index)
    split = index[700]
    peeking = forward.where(index >= split, rng.normal(0, 0.01, 1000))  # perfect, but only out of sample
    real = forward + rng.normal(0, 0.01, 1000)
    twin = real * 2 + 0.001
    values = {'peeking': {'X': peeking}, 'real': {'X': real}, 'twin': {'X': twin}, 'flat': {'X': pd.Series(1.0, index=index)}}
    selected, tested = screen(values, {'X': forward}, {'X': split}, horizon=1, min_t=2.0, max_selected=5)
    assert [item['name'] for item in selected] == ['real'] or [item['name'] for item in selected] == ['twin']
    assert any('|t|' in r for r in tested['peeking']['reasons']), 'a feature that only works out of sample is not selected'
    assert any('redundant' in r for r in tested[{'real': 'twin', 'twin': 'real'}[selected[0]['name']]]['reasons'])
    assert 'constant' in tested['flat']['reasons']


def test_company_features_without_company_data_are_marked_unavailable() -> None:
    from quanterm.autoquant.features import evaluate_presets
    from quanterm.autoquant.metrics import catalog
    values, missing = evaluate_presets(catalog(['technical', 'fundamental']), frame('random_walk'), 'X', None)
    assert set(values) == {p['name'] for p in catalog(['technical'])} and set(missing) == {p['name'] for p in catalog(['fundamental'])}


# Phase 6: hypotheses, solver, backtest gate ----------------------------------------------------------

def test_hypotheses_compile_to_valid_strategies_in_both_directions() -> None:
    from quanterm.autoquant.hypothesis import compile_definition
    from quanterm.autoquant.metrics import BY_NAME
    contrarian = compile_definition(BY_NAME['breakout_55']['pipeline'], 'contrarian', {'window': 40, 'entry': 1.5, 'exit': 0.0}, allow_short=True)
    ids = {b['id']: b for b in contrarian['blocks']}
    assert ids['f_score']['params']['other'] == 'f_peak' and ids['fz']['input'] == 'f_score', 'feature references are remapped'
    assert (ids['long_in']['op'], ids['long_in']['params']['value']) == ('lt', -1.5) and (ids['short_in']['op'], ids['short_in']['params']['value']) == ('gt', 1.5)
    trend = compile_definition(BY_NAME['momentum_20']['pipeline'], 'trend', {'window': 60, 'entry': 1.0, 'exit': 0.5})
    t = {b['id']: b for b in trend['blocks']}
    assert (t['long_in']['op'], t['long_in']['params']['value'], t['long_out']['op']) == ('gt', 1.0, 'lt') and 'short_entry' not in trend['signal']
    with pytest.raises(ValueError, match='direction'):
        compile_definition(BY_NAME['rsi_14']['pipeline'], 'sideways', {'window': 60, 'entry': 1, 'exit': 0})


@pytest.mark.parametrize('spec, message', [
    ({'objective': 'max_profit', 'variables': {'entry': {'values': [1.0]}}}, 'objective'),
    ({'variables': {'leverage': {'values': [5]}}}, 'subset'),
    ({'variables': {'entry': {'values': [0.5, 9.0]}}}, 'within'),
    ({'variables': {'entry': {'low': 0.5, 'high': 3.0, 'step': 0.01}}, 'max_evaluations': 10}, 'grid has'),
    ({'method': 'scipy', 'variables': {'entry': {'values': [0.5, 1.0]}}}, 'scipy'),
    ({'variables': {'entry': {'values': [1.0]}}, 'max_evaluations': 999}, 'max_evaluations'),
    ({'code': 'import os'}, 'unknown fields'),
])
def test_solver_specs_are_validated_before_anything_runs(spec, message) -> None:
    from quanterm.autoquant.solver import validate_spec
    with pytest.raises(ValueError, match=message):
        validate_spec(spec, max_evaluations=48)


def test_grid_random_and_scipy_find_the_same_convex_optimum_within_budget() -> None:
    from quanterm.autoquant.solver import SolverSpec, solve
    objective = lambda p: -(p['entry'] - 1.5) ** 2 - (p['exit'] - 0.25) ** 2
    grid = solve(SolverSpec(variables={'entry': {'low': 0.5, 'high': 2.5, 'step': 0.25}, 'exit': {'values': [0.0, 0.25, 0.5]}}, max_evaluations=27), objective)
    scipy = solve(SolverSpec(method='scipy', variables={'entry': {'low': 0.5, 'high': 2.5}, 'exit': {'low': -0.5, 'high': 1.0}}, max_evaluations=200), objective)
    assert grid['best_params'] == {'entry': 1.5, 'exit': 0.25} and grid['evaluations'] == 27
    assert scipy['best_params']['entry'] == pytest.approx(1.5, abs=0.01) and scipy['best_params']['exit'] == pytest.approx(0.25, abs=0.01)
    random = solve(SolverSpec(method='random', variables={'entry': {'low': 0.5, 'high': 2.5}}, max_evaluations=7, seed=3), lambda p: -abs(p['entry'] - 1.5))
    assert random['evaluations'] == 7 and random == solve(SolverSpec(method='random', variables={'entry': {'low': 0.5, 'high': 2.5}}, max_evaluations=7, seed=3),
                                                        lambda p: -abs(p['entry'] - 1.5)), 'seeded, so reproducible'
    capped = solve(SolverSpec(method='scipy', variables={'entry': {'low': 0.5, 'high': 2.5}}, max_evaluations=5), lambda p: -(p['entry'] - 1.5) ** 2)
    assert capped['evaluations'] == 5, 'the budget is a hard stop, even mid-optimizer'
    assert solve(SolverSpec(variables={'entry': {'values': [1.0]}}, max_evaluations=3), lambda p: None)['best_params'] is None


def test_portfolio_weights_use_the_risk_primitives_with_safe_fallbacks() -> None:
    from quanterm.autoquant.solver import weights
    rng = np.random.default_rng(5)
    returns = {'A': pd.Series(rng.normal(0, 0.01, 300)), 'B': pd.Series(rng.normal(0, 0.03, 300))}
    found, used = weights(returns, 'min_variance')
    assert used == 'min_variance' and found['A'] > found['B'] and sum(found.values()) == pytest.approx(1)
    inverse, used = weights(returns, 'inverse_vol')
    assert used == 'inverse_vol' and inverse['A'] == pytest.approx(0.75, abs=0.03)
    assert weights({'A': returns['A']}, 'min_variance') == ({'A': 1.0}, 'single')


def test_deflated_sharpe_punishes_search_and_rewards_real_edge() -> None:
    from quanterm.autoquant.checks import deflated_sharpe
    rng = np.random.default_rng(11)
    noise = pd.Series(rng.normal(0.0002, 0.01, 750))
    edge = pd.Series(rng.normal(0.002, 0.01, 750))  # ~3.2 annualized Sharpe over 3 years
    assert deflated_sharpe(edge, trials=30) > 0.95 and deflated_sharpe(noise, trials=30) < 0.5
    assert deflated_sharpe(noise, trials=1) > deflated_sharpe(noise, trials=100), 'more trials, more deflation'
    assert deflated_sharpe(pd.Series([0.0] * 100), trials=5) is None


# Phase 7: the real pipeline, candidates, promotion, operations ---------------------------------------

def test_golden_mean_reverting_market_passes_end_to_end_in_shadow_mode(store, tmp_path) -> None:
    record = run_synthetic({'MRV': 'mean_reverting'}, root=tmp_path / 'aq', store=store)
    assert record['status'] == 'passed', [s['summary'] for s in record['stages']]
    gate = next(s for s in record['stages'] if s['name'] == 'backtest_gate')
    assert gate['summary'].startswith('all 5 checks passed')
    candidate = record['candidate']
    assert candidate['mode'] == 'shadow' and candidate['signals'] == [] and candidate['weights'] == {'MRV': 1.0}
    from quanterm.autoquant.promote import CandidateStore
    stored = CandidateStore(store).get(candidate['id'])
    assert stored['status'] == 'shadow' and stored['definition']['kind'] == 'pipeline' and 'deflated Sharpe' in stored['explanation']
    names = {a['name'] for a in record['artifacts']}
    assert {'raw-mrv', 'clean-mrv', 'features'} <= names and all('sample' not in a for a in record['artifacts'])
    assert record['agents'] and all(not entry['used_model'] for entry in record['agents']), 'model: off → every choice is the deterministic rule'


def test_random_walks_and_bad_data_are_rejected(tmp_path) -> None:
    walk = run_synthetic({'RWK': 'random_walk'}, root=tmp_path / 'a')
    assert walk['status'] == 'rejected' and walk['candidate'] is None
    bad = run_synthetic({'BAD': 'bad_data'}, root=tmp_path / 'b')
    assert bad['status'] == 'rejected' and bad['summary'].startswith('rejected at qc_gate')


class History:
    def fetch(self, symbol, start, end, **_):
        return synthetic_fetch({symbol: 'mean_reverting'})(symbol, start, end)


def paper_arm(store):
    from quanterm.live.signals import LiveSignals
    return LiveSignals(store, history=History(), clock=lambda: datetime(2026, 12, 11, 22, tzinfo=timezone.utc)).arm


def test_paper_mode_arms_tagged_signals_only_when_the_deployment_allows_it(store, tmp_path, monkeypatch) -> None:
    from quanterm.live.signals import SignalStore
    capped = run_synthetic({'MRV': 'mean_reverting'}, root=tmp_path / 'a', store=store, config={'mode': 'paper'}, arm=paper_arm)
    assert capped['candidate']['mode'] == 'shadow' and 'capped by QUANTERM_AUTOQUANT_MODE' in capped['stages'][-1]['summary']
    monkeypatch.setenv('QUANTERM_AUTOQUANT_MODE', 'paper')
    record = run_synthetic({'MRV': 'mean_reverting'}, root=tmp_path / 'b', store=store, config={'mode': 'paper'}, arm=paper_arm)
    assert record['candidate']['mode'] == 'paper' and len(record['candidate']['signals']) == 1
    armed = SignalStore(store).get(record['candidate']['signals'][0])
    assert armed['status'] == 'active' and armed['config']['max_weight'] == 1.0 and armed['source'] == {
        'kind': 'autoquant', 'run_id': record['run_id'], 'candidate_id': record['candidate']['id']}


def test_promotion_is_one_audited_human_step_at_a_time(store) -> None:
    from quanterm.autoquant.promote import CandidateStore
    candidates = CandidateStore(store)
    record = candidates.create('a' * 32, {'feature': 'zscore_20', 'weights': {'X': 1.0}}, 'shadow')
    armed, paused = [], []
    arm = lambda r: armed.append(r['id']) or ['sig-1']
    with pytest.raises(ValueError, match='confirm'):
        candidates.promote(record['id'], 'paper', confirm=False, arm=arm)
    with pytest.raises(ValueError, match='one step at a time'):
        candidates.promote(record['id'], 'live_eligible', confirm=True, note='x' * 40, arm=arm)
    with pytest.raises(ValueError, match='shadow mode'):
        candidates.promote(record['id'], 'paper', confirm=True, arm=arm, allow_paper=False)
    assert candidates.promote(record['id'], 'paper', confirm=True, arm=arm)['signals'] == ['sig-1'] and armed == [record['id']]
    with pytest.raises(ValueError, match='justification'):
        candidates.promote(record['id'], 'candidate', confirm=True, note='looks good')
    candidates.promote(record['id'], 'candidate', confirm=True, note='survived three months of paper signals')
    retired = candidates.promote(record['id'], 'retired', confirm=True, pause=lambda ids: paused.extend(ids))
    assert paused == ['sig-1'] and [step['to'] for step in retired['approvals']] == ['shadow', 'paper', 'candidate', 'retired']
    assert retired['approvals'][1]['by'] == 'local'
    with pytest.raises(ValueError, match='retired'):
        candidates.promote(record['id'], 'paper', confirm=True, arm=arm)


def test_the_webhook_is_signed_redacted_and_best_effort() -> None:
    from quanterm.autoquant.notify import notify
    sent = {}

    class Response:
        status = 204
        def __enter__(self): return self
        def __exit__(self, *exc): return False

    def opener(request, timeout):
        sent.update(url=request.full_url, body=request.data, headers=dict(request.header_items()), timeout=timeout)
        return Response()
    record = {'run_id': 'r1', 'status': 'passed', 'summary': 'ok', 'request': 'ping me at quant@example.com', 'universe': ['A'], 'stages': [], 'candidate': None}
    assert notify(record, url='https://hooks.example/n8n', secret='s3cret', opener=opener)
    signature = 'sha256=' + hmac.new(b's3cret', sent['body'], hashlib.sha256).hexdigest()
    assert sent['headers']['X-autoquant-signature'] == signature and sent['timeout'] == 5
    assert '[email]' in json.loads(sent['body'])['request'], 'payloads pass the tracing redactor'
    assert notify(record, url='') is False and notify(record, url='file:///etc/passwd') is False
    assert notify(record, url='https://down.example', opener=lambda *a, **k: (_ for _ in ()).throw(OSError('down'))) is False


def test_sweeps_submit_due_runs_as_their_owner_and_record_failures(store) -> None:
    from quanterm.autoquant.schedules import SweepStore
    sweeps = SweepStore(store)
    with pytest.raises(ValueError, match='as_of'):
        sweeps.create({'name': 'n', 'request': {'request': 'x', 'as_of': AS_OF}, 'every_hours': 24})
    with pytest.raises(ValueError, match='every_hours'):
        sweeps.create({'name': 'n', 'request': {'request': 'x'}, 'every_hours': 0})
    sweep = sweeps.create({'name': 'Nightly MR', 'request': {'request': 'mean reversion', 'universe': ['A']}, 'every_hours': 24})
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    submitted = []
    done = sweeps.run_due(lambda body: submitted.append(body) or {'id': 'job-1'}, now)
    assert submitted == [{'request': 'mean reversion', 'universe': ['A']}] and done[0]['last_job_id'] == 'job-1' and done[0]['runs'] == 1
    assert sweeps.due(now + timedelta(hours=23)) == [] and len(sweeps.due(now + timedelta(hours=24))) == 1
    sweeps.update(sweep['id'], {'enabled': False})
    assert sweeps.due(now + timedelta(days=9)) == []
    sweeps.update(sweep['id'], {'enabled': True})
    from quanterm.autoquant.control import QuotaExceeded
    failed = sweeps.run_due(lambda body: (_ for _ in ()).throw(QuotaExceeded('daily AutoQuant run limit reached (0)')), now + timedelta(days=2))
    assert 'limit reached' in failed[0]['last_error'] and failed[0]['runs'] == 1


def test_the_daily_quota_caps_runs_per_user(store, monkeypatch) -> None:
    from quanterm.autoquant.control import QuotaExceeded, RunQuota, submit_run
    from quanterm.storage.jobs import JobStore

    class Queue:
        def submit(self, rows, request):
            key = f'job-{len(created)}'
            created.append(request)
            return JobStore(store).create(key, 'autoquant', 'A', 'autoquant:x', {'request': request})
    created = []
    monkeypatch.setenv('QUANTERM_AUTOQUANT_DAILY_RUNS', '2')
    submit_run(Queue(), store, {'request': 'one'})
    submit_run(Queue(), store, {'request': 'two'})
    with pytest.raises(QuotaExceeded, match='limit reached'):
        submit_run(Queue(), store, {'request': 'three'})
    assert RunQuota(store).used_today() == 2 and all(len(item['cancel_key']) == 32 for item in created)


def test_api_candidates_promotion_sweeps_and_quota(store, tmp_path, monkeypatch) -> None:
    from services.api import create_app
    monkeypatch.setattr('quanterm.autoquant.service.default_stages', lambda: STAGES)
    client = create_app(store=store).test_client()
    catalog = client.get('/v1/autoquant/catalog').json
    assert catalog['mode_cap'] == 'shadow' and len(catalog['features']) == 19 and catalog['solver']['bounds']['entry']['high'] == 3.0
    record = run_synthetic({'MRV': 'mean_reverting'}, root=tmp_path / 'aq', store=store)
    key = record['candidate']['id']
    assert [c['id'] for c in client.get('/v1/autoquant/candidates').json['candidates']] == [key]
    refused = client.post(f'/v1/autoquant/candidates/{key}/promote', json={'to': 'paper', 'confirm': True})
    assert refused.status_code == 400 and 'shadow mode' in refused.json['error']
    assert client.post(f'/v1/autoquant/candidates/{key}/promote', json={'to': 'paper', 'confirm': True, 'auto': True}).status_code == 400
    created = client.post('/v1/autoquant/sweeps', json={'name': 'Nightly', 'request': {'request': 'r', 'universe': ['A']}, 'every_hours': 24})
    assert created.status_code == 201
    sweep = created.json['id']
    assert client.post(f'/v1/autoquant/sweeps/{sweep}/run').status_code == 202
    assert client.patch(f'/v1/autoquant/sweeps/{sweep}', json={'enabled': False}).json['enabled'] is False
    assert client.delete(f'/v1/autoquant/sweeps/{sweep}').json == {'deleted': sweep}
    monkeypatch.setenv('QUANTERM_AUTOQUANT_DAILY_RUNS', '1')
    assert client.post('/v1/autoquant/runs', json={'request': 'one more'}).status_code == 429
    assert client.get('/v1/autoquant/candidates/missing').status_code == 404


# Phase 8: the evaluation harness ------------------------------------------------------------------------

def test_every_golden_evaluation_reaches_the_expected_verdict() -> None:
    results = run_evals()
    assert [r['name'] for r in results if not r['passed']] == [], results
    names = {r['name'] for r in results}
    assert {'mean_reverting_passes', 'stale_history_refetched', 'stale_history_rejected', 'knowledge_sync', 'knowledge_reaches_agents'} <= names
    assert any(name.startswith('mapping:') for name in names) and any(name.startswith('rule:') for name in names)
