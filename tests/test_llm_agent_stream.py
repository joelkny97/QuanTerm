"""Conversations over Server-Sent Events: streamed steps, the verified answer last, interrupts that ask for a ticker, feedback."""
from __future__ import annotations

import json
from datetime import date

import pytest
from flask import Flask, g

pytest.importorskip('langgraph.checkpoint.sqlite')

from quanterm.llm.agent import memory
from quanterm.llm.agent.graph import Orchestrator
from quanterm.storage import ResearchStore
from services.api.llm import llm_routes
from test_llm_agent_graph import CitingLLM
from test_llm_market import FakeFundamentals, FakeHistory
from test_llm_reasoning import FakeEvents, FakeNews


def events(response):
    assert response.status_code == 200 and response.mimetype == 'text/event-stream'
    out = []
    for block in response.get_data(as_text=True).split('\n\n'):
        lines = dict(line.split(': ', 1) for line in block.splitlines() if ': ' in line and not line.startswith(':'))
        if 'event' in lines:
            out.append((lines['event'], json.loads(lines['data'])))
    return out


@pytest.fixture
def client(tmp_path):
    store = ResearchStore(str(tmp_path / 'stream.sqlite3'))
    llm = CitingLLM()
    agent = Orchestrator(store, lambda: llm, history=FakeHistory(), fundamentals=FakeFundamentals(), events=FakeEvents(), news=FakeNews(),
                         today=date(2026, 10, 23), checkpointer=memory.checkpointer(store))

    class Service:
        def analyst(self):
            return agent

        def tracer(self):
            class Off:
                def score(self, *args, **kwargs):
                    return False

                def trace_path(self, trace_id):
                    return None
            return Off()

    app = Flask(__name__)

    @app.before_request
    def user():
        g.user = {'permissions': ['assistant.use']}
    app.register_blueprint(llm_routes(store, service=Service(), jobs=object()))
    return app.test_client()


def test_a_turn_streams_steps_then_the_verified_answer(client):
    thread = client.post('/v1/llm/threads', json={}).get_json()
    assert thread['title'] == 'New conversation'
    found = events(client.post(f"/v1/llm/threads/{thread['id']}/messages", json={'question': 'Analyze the financials of $AAPL'}))
    kinds = [kind for kind, _ in found]
    assert kinds[0] == 'turn' and kinds[-1] == 'final' and 'plan' in kinds and 'facts' in kinds and kinds.count('final') == 1
    steps = [payload['node'] for kind, payload in found if kind == 'step']
    assert steps[0] == 'route' and steps[-1] == 'finalize' and 'merge' in steps and 'verify' in steps
    assert not any('answer' in payload and payload.get('answer') for kind, payload in found if kind != 'final'), 'only the final event carries the answer'
    final = found[-1][1]
    assert final['guard']['output'] == 'clean' and final['cited'] and 'trace_id' not in final
    listed = client.get('/v1/llm/threads').get_json()['threads']
    assert listed[0]['title'] == 'Analyze the financials of $AAPL' and listed[0]['turns'] == 1
    saved = client.get(f"/v1/llm/threads/{thread['id']}").get_json()
    assert saved['turns'][0]['answer'] == final['answer'] and saved['pending'] is None and 'trace_id' not in saved['turns'][0]
    follow = events(client.post(f"/v1/llm/threads/{thread['id']}/messages", json={'question': 'and MSFT?'}))
    assert follow[-1][1]['symbols'] == ['MSFT'] and follow[-1][1]['intent'] == 'financials'


def test_a_missing_ticker_pauses_the_turn_until_answered(client):
    thread = client.post('/v1/llm/threads', json={'title': 'Margins'}).get_json()
    paused = events(client.post(f"/v1/llm/threads/{thread['id']}/messages", json={'question': 'how are the margins looking?'}))
    assert paused[-1][0] == 'interrupt' and paused[-1][1]['kind'] == 'ticker' and 'final' not in [kind for kind, _ in paused]
    waiting = client.get(f"/v1/llm/threads/{thread['id']}").get_json()
    assert waiting['pending']['kind'] == 'ticker' and waiting['turns'][0]['status'] == 'waiting'
    again = events(client.post(f"/v1/llm/threads/{thread['id']}/resume", json={'value': {'symbol': 'not a ticker!'}}))
    assert again[-1][0] == 'interrupt', 'an invalid answer is asked again'
    done = events(client.post(f"/v1/llm/threads/{thread['id']}/resume", json={'value': {'symbol': '$aapl'}}))
    assert done[-1][0] == 'final' and done[-1][1]['symbols'] == ['AAPL'] and any(payload.get('node') == 'clarify' for kind, payload in done if kind == 'step')
    turns = client.get(f"/v1/llm/threads/{thread['id']}").get_json()['turns']
    assert len(turns) == 1 and turns[0]['status'] == 'succeeded', 'the paused turn is completed, not duplicated'
    assert client.post(f"/v1/llm/threads/{thread['id']}/resume", json={'value': {'symbol': 'AAPL'}}).status_code == 400


def test_validation_feedback_and_privacy(client):
    thread = client.post('/v1/llm/threads', json={}).get_json()
    assert client.post(f"/v1/llm/threads/{thread['id']}/messages", json={'question': 'x'}).status_code == 400
    assert client.post('/v1/llm/threads/' + 'e' * 32 + '/messages', json={'question': 'Tell me about AAPL'}).status_code == 404
    final = events(client.post(f"/v1/llm/threads/{thread['id']}/messages", json={'question': 'Tell me about AAPL'}))[-1][1]
    sent = client.post(f"/v1/llm/threads/{thread['id']}/turns/{final['turn_id']}/feedback", json={'value': 1}).get_json()
    assert sent['saved']['value'] == 1 and sent['traced'] is False
    assert client.post(f"/v1/llm/threads/{thread['id']}/turns/{'f' * 32}/feedback", json={'value': 1}).status_code == 404
    assert client.patch(f"/v1/llm/threads/{thread['id']}", json={'title': 'Apple'}).get_json()['title'] == 'Apple'
    assert client.delete(f"/v1/llm/threads/{thread['id']}").status_code == 200
    assert client.get(f"/v1/llm/threads/{thread['id']}").status_code == 404
