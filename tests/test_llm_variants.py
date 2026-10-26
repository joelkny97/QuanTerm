"""A/B mode: the original single graph as variant B, sticky assignment per conversation, blind to users, compared for admins."""
from __future__ import annotations

import json
from datetime import date

import pytest
from flask import Flask, g

pytest.importorskip('langgraph.checkpoint.sqlite')

from quanterm.llm import variants
from quanterm.llm.agent import memory
from quanterm.llm.agent.graph import Orchestrator
from quanterm.llm.single import SingleGraph
from quanterm.storage import ResearchStore
from services.api.llm import llm_routes
from test_llm_agent_graph import CitingLLM
from test_llm_agent_stream import events
from test_llm_market import FakeFundamentals, FakeHistory
from test_llm_routing import FakeEvents, FakeNews, ScriptedLLM


def test_assignment_is_stable_and_follows_the_share():
    assert variants.assign('single', 0, 'x') == 'single' and variants.assign('orchestrated', 100, 'x') == 'orchestrated'
    keys = [f'{n:032x}' for n in range(400)]
    picked = [variants.assign('ab', 30, key) for key in keys]
    assert picked == [variants.assign('ab', 30, key) for key in keys], 'the same id always gets the same variant'
    assert 0.2 < picked.count('single') / len(picked) < 0.4
    assert set(variants.assign('ab', 0, key) for key in keys) == {'orchestrated'} and set(variants.assign('ab', 100, key) for key in keys) == {'single'}


def test_settings_validate_and_saved_values_win(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_LLM_MODE', 'single')
    settings = variants.AssistantSettings(ResearchStore(str(tmp_path / 'ab.sqlite3')))
    assert settings.current() == {'mode': 'single', 'b_share': 50, 'origin': 'environment'}
    assert settings.update(mode='ab', b_share='25', by='ada') == {'mode': 'ab', 'b_share': 25, 'origin': 'console'}
    with pytest.raises(ValueError):
        settings.update(mode='random')
    with pytest.raises(ValueError):
        settings.update(mode='ab', b_share=150)


def test_the_single_graph_answers_conversations_as_it_always_did(tmp_path):
    store = ResearchStore(str(tmp_path / 'single.sqlite3'))
    single = SingleGraph(store, lambda: ScriptedLLM(), history=FakeHistory(), fundamentals=FakeFundamentals(), events=FakeEvents(), news=FakeNews(),
                         today=date(2026, 10, 23))
    out = single.run('Analyze the financials of $AAPL')
    nodes = [step['node'] for step in out['trace']]
    assert out['variant'] == 'single' and out['intent'] == 'financials' and 'analyze' in nodes and 'synthesize' in nodes and 'draft' not in nodes
    assert [step['title'] for step in out['plan']][0] == 'Growth' and out['notes'] and out['answer'].endswith('investment advice.') and out['turn_id']
    assert single.pending('t') is None
    with pytest.raises(ValueError):
        list(single.resume('t', {'symbol': 'AAPL'}))


@pytest.fixture
def app(tmp_path):
    store = ResearchStore(str(tmp_path / 'abapi.sqlite3'))
    settings = variants.AssistantSettings(store)
    services = dict(history=FakeHistory(), fundamentals=FakeFundamentals(), events=FakeEvents(), news=FakeNews(), today=date(2026, 10, 23))
    built = {'orchestrated': Orchestrator(store, lambda: CitingLLM(), checkpointer=memory.checkpointer(store), **services),
             'single': SingleGraph(store, lambda: ScriptedLLM(), **services)}

    class Service:
        def analyst(self, variant='orchestrated'):
            return built[variant]

        def choose(self, key):
            return settings.choose(key)

        def tracer(self):
            class Off:
                def score(self, *args, **kwargs):
                    return False

                def trace_path(self, trace_id):
                    return None
            return Off()

    flask = Flask(__name__)
    role = {'permissions': ['assistant.use']}

    @flask.before_request
    def user():
        g.user = role
    flask.register_blueprint(llm_routes(store, service=Service(), jobs=object()))
    return flask, store, settings, role


def test_conversations_keep_their_variant_and_users_never_see_it(app):
    flask, store, settings, role = app
    client = flask.test_client()
    settings.update(mode='single')
    b = client.post('/v1/llm/threads', json={}).get_json()['id']
    first = events(client.post(f'/v1/llm/threads/{b}/messages', json={'question': 'Analyze the financials of $AAPL'}))[-1][1]
    assert 'variant' not in first and any(step['node'] == 'synthesize' for step in first['trace']), 'B answered, and the user is not told'
    settings.update(mode='orchestrated')
    again = events(client.post(f'/v1/llm/threads/{b}/messages', json={'question': 'and MSFT?'}))[-1][1]
    assert any(step['node'] == 'synthesize' for step in again['trace']), 'a conversation keeps the variant it started with'
    a = client.post('/v1/llm/threads', json={}).get_json()['id']
    role['permissions'] = ['assistant.use', 'users.manage']
    admin_view = events(client.post(f'/v1/llm/threads/{a}/messages', json={'question': 'Analyze the financials of $AAPL'}))[-1][1]
    assert admin_view['variant'] == 'A · orchestrated specialists'
    saved = client.get(f'/v1/llm/threads/{b}').get_json()['turns']
    assert saved[0]['variant'] == 'B · single graph'
    client.post(f"/v1/llm/threads/{a}/turns/{admin_view['turn_id']}/feedback", json={'value': 1})
    rows = {row['variant']: row for row in variants.results(store)}
    assert rows['single']['turns'] == 2 and rows['orchestrated']['turns'] == 1 and rows['orchestrated']['helpful_rate'] == 1.0
    assert rows['orchestrated']['clean'] == 1 and rows['orchestrated']['median_seconds'] is not None


def test_the_admin_console_sets_the_mode_and_shows_the_comparison(tmp_path, monkeypatch):
    from services.api import create_app
    from tests.test_admin_console import browser, csrf
    from tests.test_users import setup_admin
    monkeypatch.setenv('QUANTERM_AUTH', 'on')
    app = create_app(store=ResearchStore(str(tmp_path / 'console-ab.sqlite3')))
    client = browser(app, setup_admin(app))
    page = client.get('/admin/assistant/')
    assert page.status_code == 200 and b'B \xc2\xb7 single graph' in page.data
    saved = client.post('/admin/assistant/', data={'csrf_token': csrf(client, '/admin/assistant/'), 'mode': 'ab', 'b_share': '40'})
    assert saved.status_code == 200 and b'40% to B' in saved.data
    assert variants.AssistantSettings(app.extensions['users'].store).current()['mode'] == 'ab'


def test_the_golden_set_compares_both_variants():
    from quanterm.llm.agent import eval as evaluation
    result = evaluation.run(mode='ab', out=lambda _: None)
    assert result['summary']['orchestrated']['route_accuracy'] == 1.0
    assert result['summary']['single']['route_accuracy'] < 1.0, 'the single graph has no conversation memory, so follow-ups miss'
