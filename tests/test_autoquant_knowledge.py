"""AutoQuant data freshness and the knowledge base (rules + instruction mappings in the vector index)."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest

from quanterm.autoquant.artifacts import ArtifactStore
from quanterm.autoquant.config import AutoQuantConfig
from quanterm.autoquant.data import data_pull
from quanterm.autoquant.evals import AS_OF, HashEmbedder, synthetic_fetch
from quanterm.autoquant.freshness import check_history, is_live, lag_sessions, refresh_live
from quanterm.autoquant.knowledge import KIND, KnowledgeBase, documents, guidance, load, map_request, validate
from quanterm.autoquant.stages import StageContext
from quanterm.llm.vectors import VectorIndex
from quanterm.storage.research import ResearchStore

LLM = SimpleNamespace(embed_model=HashEmbedder.model, embed_dim=HashEmbedder.dim)


@pytest.fixture
def store(tmp_path) -> ResearchStore:
    return ResearchStore(tmp_path / 'kb.sqlite3')


def context(tmp_path, **config) -> StageContext:
    return StageContext(request='r', universe=['MRV'], as_of=AS_OF, config={**asdict(AutoQuantConfig()), **config},
                        artifacts=ArtifactStore(uuid4().hex, root=tmp_path / 'artifacts'))


# Freshness ---------------------------------------------------------------------------------------
def test_lag_counts_business_sessions_and_ignores_weekends() -> None:
    friday, sunday, wednesday = date(2026, 12, 11), date(2026, 12, 13), date(2026, 12, 16)
    assert lag_sessions(friday, sunday) == 0, 'Friday is the latest session before a Sunday as_of'
    assert lag_sessions(friday, wednesday) == 3
    assert lag_sessions(wednesday, friday) == 0, 'a bar after as_of is not a lag'


def test_check_history_flags_stale_cache_answers_and_lagging_bars() -> None:
    fresh = check_history({'stale': False, 'source': 'yahoo'}, date(2026, 12, 11), date(2026, 12, 11), 2)
    assert not fresh['needs_refresh'] and fresh['lag_sessions'] == 0 and fresh['source'] == 'yahoo'
    stale = check_history({'stale': True}, date(2026, 12, 11), date(2026, 12, 11), 2)
    assert stale['needs_refresh'] and 'provider was unavailable' in stale['reasons'][0]
    behind = check_history({}, date(2026, 12, 1), date(2026, 12, 11), 2)
    assert behind['needs_refresh'] and behind['lag_sessions'] == 8


def test_data_pull_refetches_stale_history_and_records_provenance(tmp_path) -> None:
    fresh = synthetic_fetch({'MRV': 'mean_reverting'})
    calls = []

    def stale(symbol, start, end):
        calls.append('cache')
        return {'rows': fresh(symbol, start, end)['rows'][:-10], 'stale': True, 'cached': True}

    def refetch(symbol, start, end):
        calls.append('provider')
        return {**fresh(symbol, start, end), 'source': 'synthetic', 'fetched_at': '2026-12-11T22:00:00+00:00'}
    outcome = data_pull(stale, refetch)(context(tmp_path))
    assert outcome.status == 'passed' and calls == ['cache', 'provider']
    record = outcome.output['symbols']['MRV']['freshness']
    assert record['refreshed'] and not record['needs_refresh'] and record['lag_sessions'] == 0
    assert record['reasons_before'] and outcome.output['refreshed'] == 1 and '1 refetched' in outcome.summary


def test_data_pull_never_silently_uses_stale_data(tmp_path) -> None:
    fresh = synthetic_fetch({'MRV': 'mean_reverting'})

    def stale(symbol, start, end):
        return {'rows': fresh(symbol, start, end)['rows'][:-10], 'stale': True}
    failed = data_pull(stale, stale)(context(tmp_path))
    assert failed.status == 'failed' and 'not fresh after a forced refresh' in failed.output['failed']['MRV']
    no_refetch = data_pull(stale)(context(tmp_path))
    assert no_refetch.status == 'failed' and 'cannot refetch' in no_refetch.output['failed']['MRV']
    allowed = data_pull(stale)(context(tmp_path, allow_stale_data=True))
    assert allowed.status == 'passed' and allowed.output['symbols']['MRV']['freshness']['stale'] and 'kept stale (allowed)' in allowed.summary

    def broken(symbol, start, end):
        raise ConnectionError('provider down')
    errored = data_pull(stale, broken)(context(tmp_path))
    assert errored.status == 'failed', 'a failed refetch is judged on what the first fetch returned'


def test_a_fresh_pull_is_not_refetched(tmp_path) -> None:
    def never(*_):
        raise AssertionError('fresh data must not be refetched')
    outcome = data_pull(synthetic_fetch({'MRV': 'mean_reverting'}), never)(context(tmp_path))
    assert outcome.status == 'passed' and outcome.output['refreshed'] == 0


def test_live_snapshots_refresh_only_for_runs_as_of_now_and_failures_are_recorded() -> None:
    now = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)
    assert is_live('2026-12-18T14:00:00+00:00', now=now) and not is_live('2026-06-01T14:00:00+00:00', now=now)
    seen = []

    def refresher(symbol, family):
        seen.append((symbol, family))
        if symbol == 'BAD':
            raise ValueError('no chain')
        return {'refreshed': True}
    out = refresh_live(['AAPL', 'BAD'], ['technical', 'options', 'options', 'social'], refresher)
    assert seen == [('AAPL', 'options'), ('BAD', 'options'), ('AAPL', 'social'), ('BAD', 'social')], 'technical never refreshes; families deduplicated'
    assert out['BAD']['options'] == {'refreshed': False, 'error': 'no chain'} and out['AAPL']['social'] == {'refreshed': True}
    assert refresh_live(['AAPL'], ['options'], None) == {}


def test_feature_build_refreshes_live_families_before_reading_them(tmp_path, monkeypatch) -> None:
    from quanterm.autoquant import features
    calls = []
    monkeypatch.setattr(features, 'is_live', lambda as_of: True)
    monkeypatch.setattr(features, 'evaluate_presets', lambda palette, frame, symbol, company: ({}, {p['name']: 'stubbed' for p in palette}))
    frame = pd.DataFrame({'close': [1.0 + i / 100 for i in range(300)]}, index=pd.bdate_range('2025-01-01', periods=300))

    def prepared(**config) -> StageContext:
        ctx = context(tmp_path, feature_universes=('technical', 'options'), **config)
        handle = ctx.artifacts.put(frame, 'clean-mrv')
        ctx.outputs = {'stat_gate': {'usable': ['MRV']}, 'qc_gate': {'passed': {'MRV': {'artifact': handle.id}}}}
        return ctx

    def refresher(store):
        return lambda symbol, family: calls.append((symbol, family)) or {'refreshed': True}
    outcome = features.feature_build(None, refresher)(prepared())
    assert calls == [('MRV', 'options')] and outcome.output['live_refresh'] == {'MRV': {'options': {'refreshed': True}}}
    calls.clear()
    features.feature_build(None, refresher)(prepared(refresh_live_data=False))
    assert calls == [], 'refresh_live_data: false skips it'


# Knowledge ---------------------------------------------------------------------------------------
def test_the_knowledge_file_is_valid_and_placeholders_are_filled_from_config() -> None:
    data = load()
    docs = documents(data)
    assert len(docs) == len(data['rules']) + len(data['mappings'])
    gate = next(doc for doc in docs if doc.entry == 'backtest_gate')
    config = AutoQuantConfig()
    assert f'{config.gate_min_dsr:g}' in gate.text and f'{config.gate_min_oos_sharpe:g}' in gate.text and '{' not in gate.text
    assert all('{' not in doc.text for doc in docs)


@pytest.mark.parametrize('broken, message', [
    ({'rules': [{'id': 'x', 'stages': ['nobody'], 'title': 't', 'text': 't', 'probe': 'p'}]}, 'stages must be among'),
    ({'rules': [{'id': 'x', 'stages': ['explainer'], 'title': 't', 'text': 't'}]}, 'needs probe'),
    ({'mappings': [{'id': 'm', 'keywords': ['k'], 'families': ['technical'], 'presets': ['nope'], 'text': 't', 'examples': ['e']}]}, 'unknown presets'),
    ({'mappings': [{'id': 'm', 'keywords': ['k'], 'families': ['astrology'], 'presets': ['rsi_14'], 'text': 't', 'examples': ['e']}]}, 'families must be among'),
])
def test_a_malformed_entry_is_rejected(broken, message) -> None:
    with pytest.raises(ValueError, match=message):
        validate(broken)


def test_requests_map_to_instruction_mappings_by_keyword() -> None:
    assert map_request('Mean reversion in megacap tech')['id'] == 'mean_reversion'
    assert map_request('avoid market maker momentum with the gamma flip')['id'] == 'dealer_gamma', 'more keyword hits win'
    assert map_request('something unrelated entirely') is None
    assert map_request('trending stocks') is None, 'whole words only: "trend" does not match "trending"'
    hint = guidance(map_request('mean reversion'), ['zscore_20', 'momentum_20'])
    assert hint['prefer'] == ['zscore_20'] and hint['direction'] == 'contrarian' and 'evidence decides' in hint['note']


def test_sync_embeds_once_updates_changed_entries_and_removes_deleted_ones(store) -> None:
    data = load()
    first = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=LLM, data=data).sync()
    assert first['written'] == first['documents'] == len(documents(data))
    assert KnowledgeBase(store, embedder=HashEmbedder(), llm_config=LLM, data=data).sync()['written'] == 0
    edited = json.loads(json.dumps(data))
    edited['rules'][0]['text'] += ' Edited.'
    edited['rules'] = edited['rules'][:-1]
    result = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=LLM, data=edited).sync()
    assert result['written'] == 1 and result['removed'] == 2, 'the edited rule is re-embedded; its old version and the deleted rule go'
    index = VectorIndex(store, model=LLM.embed_model, dim=LLM.embed_dim)
    assert len(index.ids(KIND)) == len(documents(edited))
    assert index.count() == len(documents(edited)), 'only knowledge rows: nothing else touched'


def test_retrieval_filters_by_agent_and_falls_back_to_keywords(store) -> None:
    base = KnowledgeBase(store, embedder=HashEmbedder(), llm_config=LLM)
    base.sync()
    found = base.retrieve('which grid or scipy search method', stage='solver_author', k=3)
    assert found[0]['source'] == 'rule:solver_search' and all(set(item) == {'text', 'source', 'score', 'id'} for item in found)
    explainer = {item['source'] for item in base.retrieve('promotion to paper', stage='explainer', k=10)}
    assert 'rule:solver_search' not in explainer and 'rule:shadow_first' in explainer

    class Broken:
        def embed_query(self, text):
            raise ConnectionError('embedder down')
    offline = KnowledgeBase(store, embedder=Broken(), llm_config=LLM)
    offline.mode = 'vector'
    assert offline.retrieve('stale data provider down', stage='explainer', k=1)[0]['source'] == 'rule:fresh_data'
    assert offline.mode == 'keyword' and 'vector search failed' in offline.reason


def test_runs_skip_embedding_when_keyword_only_is_set(store, monkeypatch) -> None:
    class Exploding:
        def embed_documents(self, texts):
            raise AssertionError('must not embed')
    monkeypatch.setenv('QUANTERM_AUTOQUANT_KNOWLEDGE', 'keyword')
    base = KnowledgeBase(store, embedder=Exploding(), llm_config=LLM)
    assert base.ensure() == 'keyword' and 'keyword' in base.reason
    monkeypatch.setenv('QUANTERM_AUTOQUANT_KNOWLEDGE', 'auto')
    failing = KnowledgeBase(store, embedder=Exploding(), llm_config=LLM)
    assert failing.ensure() == 'keyword' and 'vector index unavailable' in failing.reason, 'an embedder failure degrades, never raises'


def test_the_knowledge_api_lists_syncs_and_previews_mappings(store, monkeypatch) -> None:
    from quanterm.autoquant import knowledge
    from services.api import create_app
    client = create_app(store=store).test_client()
    listed = client.get('/v1/autoquant/knowledge').json
    assert listed['status']['documents'] == len(listed['rules']) + len(listed['mappings']) and listed['status']['indexed'] == 0
    assert any(rule['id'] == 'fresh_data' and '{' not in rule['text'] for rule in listed['rules'])
    assert client.get('/v1/autoquant/knowledge/map?request=fade%20overbought%20semis').json['mapping']['id'] == 'mean_reversion'
    assert client.get('/v1/autoquant/knowledge/map?request=').json['mapping'] is None

    original = knowledge.KnowledgeBase.__init__
    monkeypatch.setattr(knowledge.KnowledgeBase, '__init__', lambda self, store=None, **kw: original(self, store, embedder=HashEmbedder(), llm_config=LLM))
    synced = client.post('/v1/autoquant/knowledge/sync', json={}).json
    assert synced['result']['written'] == synced['status']['documents'] and synced['status']['mode'] == 'vector'
    assert client.get('/v1/autoquant/knowledge').json['status']['reason'] == 'index is in sync with knowledge.json'

    class Down:
        def embed_documents(self, texts):
            raise ConnectionError('embedding endpoint unreachable')
    other = SimpleNamespace(embed_model='another-model', embed_dim=HashEmbedder.dim)  # nothing indexed yet for this model
    monkeypatch.setattr(knowledge.KnowledgeBase, '__init__', lambda self, store=None, **kw: original(self, store, embedder=Down(), llm_config=other))
    failed = client.post('/v1/autoquant/knowledge/sync', json={})
    assert failed.status_code == 400 and 'ConnectionError' in failed.json['error'] and 'keyword ranking' in failed.json['error']
