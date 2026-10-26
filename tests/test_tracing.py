"""Langfuse tracing: the admin-only gate (tickets, gate sessions), settings secrecy, redaction, run metadata, trace links and feedback."""
from __future__ import annotations

import re
import sqlite3
from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest

from quanterm.storage import ResearchStore
from quanterm.tracing import langfuse as tracing
from quanterm.tracing.gate import COOKIE, TracingGate, safe_next
from quanterm.tracing.settings import TracingSettings, invalidate
from services.api import create_app
from tests.test_admin_console import browser, csrf
from tests.test_users import add_user, setup_admin


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_AUTH', 'on')
    for name in ('LANGFUSE_HOST', 'LANGFUSE_PUBLIC_KEY', 'LANGFUSE_SECRET_KEY', 'QUANTERM_TRACING', 'QUANTERM_TRACING_GATE_URL'):
        monkeypatch.delenv(name, raising=False)
    invalidate()
    return create_app(store=ResearchStore(str(tmp_path / 'tracing.sqlite3')))


def open_gate(app, token, next_path='/project/p1/traces/t1'):
    """Console → ticket → gate enter; returns the gate cookie (or None) and the enter response."""
    console = browser(app, token).get(f'/admin/tracing/open?next={next_path}')
    assert console.status_code == 302, console.data[:200]
    target = urlparse(console.headers['Location'])
    assert f'{target.scheme}://{target.netloc}' == 'http://127.0.0.1:3100' and target.path == '/_qt/enter'
    query = parse_qs(target.query)
    gate = app.test_client()
    entered = gate.get(f"/v1/tracing/enter?ticket={query['ticket'][0]}&next={query['next'][0]}")
    cookie = gate.get_cookie(COOKIE)
    return (cookie.value if cookie else None), entered, query['ticket'][0]


def gate_check(app, cookie):
    client = app.test_client()
    if cookie:
        client.set_cookie(COOKIE, cookie)
    return client.get('/v1/tracing/auth').status_code


def test_only_admins_from_the_console_pass_the_gate(app):
    admin = setup_admin(app)
    analyst = add_user(app, admin, 'ana', 'analyst')
    assert gate_check(app, None) == 401 and gate_check(app, 'made-up') == 401
    assert browser(app, analyst).get('/admin/tracing/open').status_code == 403
    assert browser(app).get('/admin/tracing/open').status_code == 302 and '/login' in browser(app).get('/admin/tracing/open').headers['Location']
    cookie, entered, ticket = open_gate(app, admin)
    assert entered.status_code == 302 and entered.headers['Location'] == '/project/p1/traces/t1'
    assert cookie and gate_check(app, cookie) == 204
    again = app.test_client().get(f'/v1/tracing/enter?ticket={ticket}')
    assert again.status_code == 403, 'tickets work once'


def test_gate_access_ends_with_the_admin_session_role_or_account(app):
    admin = setup_admin(app)
    users = app.extensions['users']
    me = next(user for user in users.users() if user['username'] == 'ada')
    cookie, _, _ = open_gate(app, admin)
    second = setup_second_admin(app, admin)
    users.update(me['id'], {'role': 'researcher'}, acting={'id': second})
    assert gate_check(app, cookie) == 401, 'a demoted admin is refused at the next request'
    users.update(me['id'], {'role': 'admin'}, acting={'id': second})
    assert gate_check(app, cookie) == 204, 'the permission is checked on every request'
    app.test_client().post('/v1/auth/logout', headers={'Authorization': f'Bearer {admin}'})
    assert gate_check(app, cookie) == 401, 'signing out of the app ends gate access'
    fresh = app.test_client().post('/v1/auth/login', json={'username': 'ada', 'password': 'correct-horse-1'}).get_json()['token']
    cookie, _, _ = open_gate(app, fresh)
    users.sign_out_everywhere(me['id'])
    assert gate_check(app, cookie) == 401


def setup_second_admin(app, admin_token):
    users = app.extensions['users']
    return users.create({'username': 'bob', 'password': 'another-pass-2', 'role': 'admin'})['id']


def test_tickets_expire_and_next_paths_stay_on_the_gate(app, tmp_path):
    admin = setup_admin(app)
    users = app.extensions['users']
    gate = TracingGate(users.store, users)
    me = next(user for user in users.users() if user['username'] == 'ada')
    ticket = gate.issue_ticket(me['id'], admin, 'https://evil.example/x')
    with sqlite3.connect(tmp_path / 'tracing.sqlite3') as db:
        db.execute("UPDATE tracing_tickets SET expires_at='2000-01-01T00:00:00+00:00'")
    assert gate.redeem(ticket) is None
    assert [safe_next(value) for value in ('//evil.example', 'https://x', '/project/a', '', None, '/\\evil')] == ['/', '/', '/project/a', '/', '/', '/']


def test_settings_keep_the_secret_key_encrypted_and_out_of_the_console(app, tmp_path):
    admin = setup_admin(app)
    client = browser(app, admin)
    token = csrf(client, '/admin/tracing/')
    saved = client.post('/admin/tracing/', data={'csrf_token': token, 'action': 'save', 'enabled': 'y', 'host': 'http://langfuse-web:3000',
                                                 'public_key': 'pk-lf-local', 'secret_key': 'sk-lf-very-secret-1234', 'gate_url': 'http://127.0.0.1:3100'})
    assert saved.status_code == 200 and b'very-secret' not in saved.data and b'1234' in saved.data
    with sqlite3.connect(tmp_path / 'tracing.sqlite3') as db:
        stored = dict(db.execute('SELECT key, value FROM tracing_settings').fetchall())
    assert stored['enabled'] == '1' and 'very-secret' not in stored['secret_key']
    settings = TracingSettings(app.extensions['users'].store)
    assert settings.current()['secret_key'] == 'sk-lf-very-secret-1234' and settings.current()['configured']
    token = csrf(client, '/admin/tracing/')
    client.post('/admin/tracing/', data={'csrf_token': token, 'action': 'save', 'enabled': 'y', 'host': 'http://langfuse-web:3000', 'public_key': 'pk-lf-local',
                                         'secret_key': '', 'gate_url': 'http://127.0.0.1:3100'})
    assert settings.current()['secret_key'] == 'sk-lf-very-secret-1234', 'a blank secret keeps the saved one'
    assert browser(app, add_user(app, admin, 'rita', 'researcher')).get('/admin/tracing/').status_code == 403


def test_redaction_masks_emails_keys_and_tokens():
    text = ('mail jane.doe@example.com, key sk-ant-abcdefghijklmnop1234 and pk-lf-1234abcd-ef, Bearer abcdefghijklmnopqrstuvwxyz, '
            'api_key=hunter22secret, jwt eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0NTY3.SflKxwRJSMeKKF2QT4fw, run:' + 'a' * 32)
    masked = tracing.redact({'q': [text]})['q'][0]
    for secret in ('jane.doe', 'sk-ant-', 'pk-lf-1234', 'abcdefghijklmnopqrstuvwxyz', 'hunter22', 'eyJhbGci'):
        assert secret not in masked
    assert 'a' * 32 in masked, 'QuanTerm ids are not secrets'


class FakeHandler:
    def __init__(self, public_key=None):
        self.last_trace_id = 'trace-123'


class FakeClient:
    def __init__(self):
        self.scores = []

    def get_trace_url(self, trace_id):
        return f'http://langfuse-web:3000/project/proj1/traces/{trace_id}'

    def create_score(self, **kwargs):
        self.scores.append(kwargs)


def test_runs_carry_session_user_and_tags_and_admins_get_console_trace_links(app, monkeypatch):
    from langchain_core.callbacks import BaseCallbackHandler

    seen = {}

    class Handler(BaseCallbackHandler):
        last_trace_id = 'trace-123'

        def on_chain_start(self, serialized, inputs, *, metadata=None, run_id=None, parent_run_id=None, **kwargs):
            if parent_run_id is None:
                seen.update(metadata or {})

    client = FakeClient()
    tracer = tracing.Tracer(TracingSettings(app.extensions['users'].store))
    monkeypatch.setattr(tracer, 'client', lambda: client)
    monkeypatch.setattr(tracer, '_key', ('h', 'pk', 'sk'))
    monkeypatch.setattr('langfuse.langchain.CallbackHandler', lambda public_key=None: Handler())

    from quanterm.llm.agent.graph import Orchestrator
    from tests.test_llm_agent_graph import CitingLLM
    from tests.test_llm_market import FakeFundamentals, FakeHistory
    from tests.test_llm_routing import FakeEvents, FakeNews
    llm = CitingLLM()
    orchestrator = Orchestrator(app.extensions['users'].store, lambda: llm, history=FakeHistory(), fundamentals=FakeFundamentals(), events=FakeEvents(),
                                news=FakeNews(), today=date(2026, 10, 23), tracer=tracer, trace_meta={'provider': 'ollama', 'model': 'qwen2.5:3b'})
    out = orchestrator.run('Analyze the financials of $AAPL', config={'configurable': {'thread_id': 'thread-9'}})
    assert out['trace_id'] == 'trace-123'
    assert seen['langfuse_session_id'] == 'thread-9' and seen['langfuse_user_id'] == 'local' and seen['model'] == 'qwen2.5:3b'
    assert {'assistant', 'intent:financials', 'profile:small'} <= set(seen['langfuse_tags'])
    assert tracer.trace_path('trace-123') == '/project/proj1/traces/trace-123'
    assert tracer.score('trace-123', 1, 'mail me at a@b.co') and client.scores[0]['comment'] == 'mail me at [email]'


def test_tracing_off_creates_nothing(app):
    tracer = tracing.Tracer(TracingSettings(app.extensions['users'].store))
    assert tracer.client() is None and tracer.start(session_id='s', user_id='u', tags=[], metadata={}) is None and tracer.score('t', 1) is False


def test_feedback_is_kept_and_trace_ids_reach_only_admins_as_console_links(tmp_path):
    import time
    from flask import Flask, g
    from quanterm.llm.agent.analyses import Analyses
    from services.api.llm import llm_routes

    client = FakeClient()

    class Service:
        def tracer(self):
            fake = tracing.Tracer.__new__(tracing.Tracer)
            fake.client = lambda: client
            fake.trace_path = lambda trace_id: f'/project/proj1/traces/{trace_id}'
            fake.score = lambda trace_id, value, comment=None: bool(client.create_score(name='user_rating', value=value, trace_id=trace_id)) or True
            return fake

    class Analyst:
        def run(self, question, symbol=None, mode=None, refs=None, on_update=lambda _: None):
            result = {'intent': 'lookup', 'trace': [{'node': 'finalize', 'detail': '', 'ms': 0}], 'answer': 'done', 'trace_id': 'trace-9', 'turn_id': 'turn-9'}
            on_update(result)
            return result

    store = ResearchStore(str(tmp_path / 'feedback.sqlite3'))
    app = Flask(__name__)
    role = {'permissions': []}

    @app.before_request
    def user():
        g.user = role
    app.register_blueprint(llm_routes(store, service=Service(), jobs=object(), analyses=Analyses(lambda: Analyst())))
    http = app.test_client()
    started = http.post('/v1/llm/analyze', json={'question': 'Tell me about AAPL'}).get_json()
    for _ in range(100):
        found = http.get(f"/v1/llm/analyses/{started['id']}").get_json()
        if found['status'] != 'running':
            break
        time.sleep(0.02)
    assert 'trace_id' not in found and 'trace_url' not in found, 'non-admins never see trace ids'
    role['permissions'] = ['users.manage']
    found = http.get(f"/v1/llm/analyses/{started['id']}").get_json()
    assert 'trace_id' not in found and found['trace_url'] == '/admin/tracing/open?next=%2Fproject%2Fproj1%2Ftraces%2Ftrace-9'
    assert http.post(f"/v1/llm/analyses/{started['id']}/feedback", json={'value': 5}).status_code == 400
    sent = http.post(f"/v1/llm/analyses/{started['id']}/feedback", json={'value': 1, 'comment': 'useful'}).get_json()
    assert sent['traced'] is True and sent['saved']['value'] == 1 and 'trace_id' not in sent['saved']
    http.post(f"/v1/llm/analyses/{started['id']}/feedback", json={'value': 0})
    with store.connect() as db:
        assert [tuple(row) for row in db.execute('SELECT turn_id, value FROM llm_feedback').fetchall()] == [('turn-9', 0)], 'one rating per answer, the latest wins'
    assert client.scores[0] == {'name': 'user_rating', 'value': 1, 'trace_id': 'trace-9'}
    assert http.post('/v1/llm/analyses/' + 'f' * 32 + '/feedback', json={'value': 1}).status_code == 404
