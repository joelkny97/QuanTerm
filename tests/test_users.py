"""Users, roles, sessions and per-user ownership of saved work (authentication on). Yahoo session auth is tested in test_auth.py."""
from __future__ import annotations

import sqlite3

import pytest

from quanterm.auth import ownership
from quanterm.auth.context import acting_as, owner
from quanterm.auth.store import AuthStore
from quanterm.storage import ResearchStore
from quanterm.storage.results import SessionStore
from services.api import create_app

ADMIN = {'username': 'ada', 'password': 'correct-horse-1', 'display_name': 'Ada Admin'}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_AUTH', 'on')
    return create_app(store=ResearchStore(str(tmp_path / 'auth.sqlite3')))


def signed_in(app, token):
    client = app.test_client()
    client.environ_base['HTTP_AUTHORIZATION'] = f'Bearer {token}'
    return client


def setup_admin(app):
    """Admins come from the admin console (python -m quanterm.auth create-user … --role admin), which calls the store directly."""
    app.extensions['users'].create({**ADMIN, 'role': 'admin'}, claim=True)
    response = app.test_client().post('/v1/auth/login', json={'username': ADMIN['username'], 'password': ADMIN['password']})
    assert response.status_code == 200
    return response.get_json()['token']


def add_user(app, admin_token, username, role, password='password-123'):
    created = signed_in(app, admin_token).post('/v1/auth/users', json={'username': username, 'password': password, 'role': role})
    assert created.status_code == 201, created.get_json()
    login = app.test_client().post('/v1/auth/login', json={'username': username, 'password': password})
    return login.get_json()['token']


def test_first_admin_comes_from_the_console_then_login_and_sign_out(app):
    anonymous = app.test_client()
    status = anonymous.get('/v1/auth/status').get_json()
    assert status['user'] is None and 'needs_setup' not in status and 'setup_command' not in status, 'the public page says nothing about setup or admins'
    assert anonymous.get('/health').status_code == 200, 'health stays public'
    assert anonymous.get('/v1/research/sessions').status_code == 401
    assert anonymous.post('/v1/auth/setup', json=ADMIN).status_code in (401, 404, 405), 'there is no web setup: admins come from the console'
    token = setup_admin(app)
    me = signed_in(app, token).get('/v1/auth/me').get_json()['user']
    assert me['username'] == 'ada' and me['role'] == 'admin' and 'users.manage' in me['permissions'] and 'password_hash' not in me
    assert anonymous.post('/v1/auth/login', json={'username': 'ada', 'password': 'wrong-password-1'}).status_code == 401
    assert anonymous.post('/v1/auth/login', json={'username': 'nobody', 'password': 'wrong-password-1'}).get_json()['error'] == 'wrong username or password'
    assert signed_in(app, token).post('/v1/auth/logout').status_code == 200
    assert signed_in(app, token).get('/v1/auth/me').status_code == 401, 'the token is gone after signing out'
    assert signed_in(app, 'forged-token').get('/v1/research/sessions').status_code == 401


def test_tokens_are_stored_hashed(app, tmp_path):
    token = setup_admin(app)
    with sqlite3.connect(tmp_path / 'auth.sqlite3') as db:
        stored = [row[0] for row in db.execute('SELECT token_hash FROM user_sessions')]
        hashes = [row[0] for row in db.execute('SELECT password_hash FROM users')]
    assert stored and token not in stored and all(len(value) == 64 for value in stored)
    assert hashes[0].startswith('$argon2id$') and ADMIN['password'] not in hashes[0]


def test_legacy_werkzeug_hashes_still_sign_in_and_are_upgraded_to_argon2id(app, tmp_path):
    from werkzeug.security import generate_password_hash
    setup_admin(app)
    with sqlite3.connect(tmp_path / 'auth.sqlite3') as db:
        db.execute('UPDATE users SET password_hash=?', (generate_password_hash(ADMIN['password'], method='pbkdf2:sha256:600000'),))
    client = app.test_client()
    assert client.post('/v1/auth/login', json={'username': ADMIN['username'], 'password': 'wrong-password-9'}).status_code == 401
    assert client.post('/v1/auth/login', json={'username': ADMIN['username'], 'password': ADMIN['password']}).status_code == 200
    with sqlite3.connect(tmp_path / 'auth.sqlite3') as db:
        assert db.execute('SELECT password_hash FROM users').fetchone()[0].startswith('$argon2id$')
    assert client.post('/v1/auth/login', json={'username': ADMIN['username'], 'password': ADMIN['password']}).status_code == 200


def test_roles_gate_routes(app):
    admin = setup_admin(app)
    analyst = signed_in(app, add_user(app, admin, 'ana', 'analyst'))
    developer = signed_in(app, add_user(app, admin, 'dev', 'developer'))
    assert analyst.post('/v1/research/sessions', json={'name': 'Mine', 'mode': 'rules', 'state': {}}).status_code == 201, 'analysts save their own work'
    blocked = analyst.get('/v1/notebooks')
    assert blocked.status_code == 403 and blocked.get_json()['permission'] == 'code.run'
    assert analyst.post('/v1/signals/armed', json={}).status_code == 403
    assert analyst.post('/v1/connectors/url', json={}).status_code == 403
    assert analyst.get('/v1/auth/users').status_code == 403
    assert analyst.delete('/v1/data/cache').status_code == 403
    assert developer.get('/v1/notebooks').status_code == 200
    assert developer.delete('/v1/data/cache').status_code == 403, 'only admins clear shared data'
    roles = signed_in(app, admin).get('/v1/auth/roles').get_json()
    assert [role['name'] for role in roles['roles']] == ['admin', 'developer', 'researcher', 'analyst']


def test_each_user_sees_only_their_own_work(app):
    admin = setup_admin(app)
    alice = signed_in(app, add_user(app, admin, 'alice', 'researcher'))
    bob = signed_in(app, add_user(app, admin, 'bob', 'researcher'))
    session = alice.post('/v1/research/sessions', json={'name': 'Alice idea', 'mode': 'rules', 'state': {}}).get_json()
    assert [item['name'] for item in alice.get('/v1/research/sessions').get_json()['sessions']] == ['Alice idea']
    assert bob.get('/v1/research/sessions').get_json()['sessions'] == []
    assert bob.get(f"/v1/research/sessions/{session['id']}").status_code == 404
    assert bob.delete(f"/v1/research/sessions/{session['id']}").status_code == 404
    assert alice.get(f"/v1/research/sessions/{session['id']}").status_code == 200, "bob's delete did not touch alice's session"
    # Each user starts with their own watchlist and changes only theirs.
    assert alice.post('/v1/watchlist', json={'symbol': 'NVDA', 'source': 'yahoo_quotes'}).status_code in (200, 201)
    watch = lambda client: sorted(item['symbol'] for item in client.get('/v1/watchlist').get_json()['tickers'])
    assert 'NVDA' in watch(alice) and 'NVDA' not in watch(bob) and 'AAPL' in watch(bob)
    sheet = alice.post('/v1/balance-sheets', json={'name': 'Household'}).get_json()
    assert bob.get(f"/v1/balance-sheets/{sheet['id']}").status_code == 404 and bob.get('/v1/balance-sheets').get_json()['sheets'] == []


def test_stores_scope_runs_datasets_and_jobs_by_owner(tmp_path):
    store = ResearchStore(str(tmp_path / 'owned.sqlite3'))
    report = {'manifest': {'config': {'symbol': 'AAA', 'strategy': 'sma_cross'}}, 'metrics': {'total_return': 0.1}, 'snapshots': [{}], 'fills': [], 'signals': [], 'pending_signal': None}
    with acting_as({'id': 'u1'}):
        assert owner() == 'u1'
        store.save_run('a' * 32, report)
        dataset = store.save_dataset({'symbol': 'AAA', 'rows': [{'close': 1}]}, source='test', kind='history')
    with acting_as({'id': 'u2'}):
        assert store.runs() == [] and store.run('a' * 32) is None and store.dataset(dataset) is None and store.books() == {'portfolios': [], 'orderbooks': []}
    with acting_as({'id': 'u1'}):
        assert [run['id'] for run in store.runs()] == ['a' * 32] and store.dataset(dataset)['symbol'] == 'AAA'
    from services.api.jobs import ResearchJobs
    jobs = ResearchJobs(runner=lambda rows, config, **_: {'ok': True}, describe=lambda config: {'symbol': 'AAA', 'strategy': 's'})
    with acting_as({'id': 'u1'}):
        job = jobs.submit([], object())
    with acting_as({'id': 'u2'}):
        assert jobs.list() == [] and jobs.get(job['id']) is None
    with acting_as({'id': 'u1'}):
        assert [item['id'] for item in jobs.list()] == [job['id']]
    jobs.shutdown()
    assert ownership.counts(store, 'u1') == {'runs': 1, 'portfolio_books': 1, 'order_books': 1, 'datasets': 1}
    assert ownership.delete_owned(store, 'u1')['runs'] == 1 and ownership.counts(store, 'u1') == {}


def test_user_management_rules(app):
    admin = setup_admin(app)
    root = signed_in(app, admin)
    me = root.get('/v1/auth/me').get_json()['user']
    assert root.delete(f"/v1/auth/users/{me['id']}").status_code == 400, 'admins cannot delete themselves'
    assert root.patch(f"/v1/auth/users/{me['id']}", json={'role': 'analyst'}).get_json()['error'] == 'keep at least one active admin'
    assert root.patch(f"/v1/auth/users/{me['id']}", json={'display_name': 'Ada L.'}).get_json()['user']['display_name'] == 'Ada L.'
    carol_token = add_user(app, admin, 'carol', 'researcher')
    carol = signed_in(app, carol_token)
    carol.post('/v1/research/sessions', json={'name': 'Carol', 'mode': 'rules', 'state': {}})
    users = root.get('/v1/auth/users').get_json()['users']
    record = next(user for user in users if user['username'] == 'carol')
    assert record['data'] == {'research_sessions': 1, 'tickers': 4}
    assert root.post('/v1/auth/users', json={'username': 'carol', 'password': 'password-123'}).get_json()['error'] == 'that username is taken'
    assert root.patch(f"/v1/auth/users/{record['id']}", json={'role': 'analyst'}).get_json()['user']['role'] == 'analyst'
    assert root.patch(f"/v1/auth/users/{record['id']}", json={'is_active': False}).get_json()['user']['is_active'] is False
    assert carol.get('/v1/auth/me').status_code == 401, 'deactivating signs the user out everywhere'
    assert app.test_client().post('/v1/auth/login', json={'username': 'carol', 'password': 'password-123'}).status_code == 401
    deleted = root.delete(f"/v1/auth/users/{record['id']}").get_json()
    assert deleted['data_deleted'] == {'research_sessions': 1, 'tickers': 4}
    assert [user['username'] for user in root.get('/v1/auth/users').get_json()['users']] == ['ada']


def test_password_change_needs_the_current_password(app):
    token = setup_admin(app)
    client = signed_in(app, token)
    assert client.patch('/v1/auth/me', json={'password': 'new-password-22', 'current_password': 'nope'}).status_code == 401
    assert client.patch('/v1/auth/me', json={'password': 'new-password-22', 'current_password': ADMIN['password']}).status_code == 200
    assert app.test_client().post('/v1/auth/login', json={'username': 'ada', 'password': 'new-password-22'}).status_code == 200


def test_older_databases_are_migrated_and_claimed_by_the_first_admin(tmp_path):
    path = tmp_path / 'old.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE tickers (symbol TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(symbol, source));
            INSERT INTO tickers VALUES ('TSLA', 'yahoo_quotes', '2026-01-01');
            CREATE TABLE research_sessions (id TEXT PRIMARY KEY, name TEXT NOT NULL, mode TEXT NOT NULL, updated_at TEXT NOT NULL, body BLOB NOT NULL);
        ''')
    store = ResearchStore(str(path))
    sessions = SessionStore(store)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO research_sessions (id, name, mode, updated_at, body) VALUES ('s1', 'Old work', 'rules', '2026-01-01', x'789c8bae0500011500b9')")
        assert 'owner_id' in [row[1] for row in db.execute('PRAGMA table_info(research_sessions)')]
        assert 'PRIMARY KEY (owner_id, symbol, source)' in db.execute("SELECT sql FROM sqlite_master WHERE name='tickers'").fetchone()[0]
    admin = AuthStore(store).create({**ADMIN}, claim=True)
    with acting_as(admin):
        assert [item['name'] for item in sessions.list()] == ['Old work']
        assert 'TSLA' in [item['symbol'] for item in store.tickers()]


def test_the_ledger_only_serves_sheets_the_caller_owns():
    from services.ledger import create_ledger_app
    from services.ledger.balance_client import Denied

    class Balance:
        calls = []

        def get_sheet(self, sheet_id):
            self.calls.append(sheet_id)
            if sheet_id == 'a' * 32:
                raise Denied(401, 'sign in to continue')
            if sheet_id == 'b' * 32:
                raise KeyError(sheet_id)  # someone else's sheet: the API answers not found
            return {'id': sheet_id, 'items': []}

    class Ledger:
        class store:
            @staticmethod
            def documents(sheet_id):
                return []

    balance = Balance()
    client = create_ledger_app(Ledger(), balance).test_client()
    assert client.get(f"/v1/ledger/sheets/{'a' * 32}/documents").status_code == 401
    assert client.get(f"/v1/ledger/sheets/{'b' * 32}/documents").status_code == 404
    mine = f"/v1/ledger/sheets/{'c' * 32}/documents"
    assert client.get(mine).status_code == 200 and client.get(mine).status_code == 200
    assert balance.calls.count('c' * 32) == 1, 'ownership is confirmed once and cached briefly'


def test_admins_manage_every_account_from_the_portal(app):
    root = signed_in(app, setup_admin(app))
    grace = root.post('/v1/auth/users', json={'username': 'grace', 'password': 'password-456', 'role': 'admin'})
    assert grace.status_code == 201 and grace.get_json()['user']['role'] == 'admin', 'the portal can add more administrators'
    dave = root.post('/v1/auth/users', json={'username': 'dave', 'password': 'password-123', 'role': 'researcher'}).get_json()['user']
    assert root.patch(f"/v1/auth/users/{dave['id']}", json={'role': 'admin'}).get_json()['user']['role'] == 'admin'
    second = grace.get_json()['user']
    assert root.patch(f"/v1/auth/users/{second['id']}", json={'password': 'reset-pass-789'}).status_code == 200
    assert root.patch(f"/v1/auth/users/{second['id']}", json={'role': 'analyst'}).get_json()['user']['role'] == 'analyst'
    assert root.delete(f"/v1/auth/users/{dave['id']}").status_code == 200


def test_people_can_create_their_own_non_admin_accounts(app, monkeypatch):
    anonymous = app.test_client()
    early = anonymous.post('/v1/auth/register', json={'username': 'early', 'password': 'password-123', 'role': 'analyst'})
    assert early.status_code == 201 and early.get_json()['user']['role'] == 'analyst', 'sign-up is ordinary, admin or not'
    setup_admin(app)
    status = anonymous.get('/v1/auth/status').get_json()
    assert status['signup'] == 'open' and [role['name'] for role in status['signup_roles']] == ['analyst', 'researcher', 'developer']
    refused = anonymous.post('/v1/auth/register', json={'username': 'eve', 'password': 'password-123', 'role': 'admin'})
    assert refused.status_code == 400 and 'admin' not in refused.get_json()['error'], 'the refusal does not advertise the admin role'
    created = anonymous.post('/v1/auth/register', json={'username': 'nina', 'password': 'password-123', 'role': 'developer', 'display_name': 'Nina'})
    assert created.status_code == 201 and created.get_json()['user']['role'] == 'developer'
    assert signed_in(app, created.get_json()['token']).get('/v1/notebooks').status_code == 200, 'open sign-up signs you in with the chosen role'
    assert anonymous.post('/v1/auth/register', json={'username': 'nina', 'password': 'password-123', 'role': 'analyst'}).get_json()['error'] == 'that username is taken'

    monkeypatch.setenv('QUANTERM_SIGNUP', 'approval')
    pending = anonymous.post('/v1/auth/register', json={'username': 'omar', 'password': 'password-123', 'role': 'researcher'})
    assert pending.status_code == 201 and pending.get_json()['pending'] is True and 'token' not in pending.get_json()
    assert anonymous.post('/v1/auth/login', json={'username': 'omar', 'password': 'password-123'}).status_code == 401, 'waits for an administrator'
    monkeypatch.setenv('QUANTERM_SIGNUP', 'off')
    assert anonymous.post('/v1/auth/register', json={'username': 'pat', 'password': 'password-123'}).status_code == 403
    assert anonymous.get('/v1/auth/status').get_json()['signup_roles'] == []
    monkeypatch.setenv('QUANTERM_SIGNUP', 'open')
    codes = [anonymous.post('/v1/auth/register', json={'username': f'spam{i}', 'password': 'password-123'}).status_code for i in range(12)]
    assert 429 in codes, 'sign-ups are rate limited per address'


def test_forgot_and_reset_password(app, caplog):
    setup_admin(app)
    anonymous = app.test_client()
    anonymous.post('/v1/auth/register', json={'username': 'kim', 'password': 'password-123', 'role': 'analyst', 'email': 'kim@example.com'})
    session = anonymous.post('/v1/auth/login', json={'username': 'kim', 'password': 'password-123'}).get_json()['token']
    unknown = anonymous.post('/v1/auth/password/forgot', json={'identifier': 'nobody@example.com'})
    with caplog.at_level('WARNING', logger='quanterm.auth'):
        known = anonymous.post('/v1/auth/password/forgot', json={'identifier': 'KIM@example.com'})
    assert unknown.get_json() == known.get_json() and known.status_code == 200, 'the reply never reveals whether the account exists'
    link = next(record.getMessage() for record in caplog.records if 'reset-password?token=' in record.getMessage())
    token = link.split('token=')[1].split(' ')[0]
    from urllib.parse import unquote
    token = unquote(token)
    kim = next(user for user in signed_in(app, setup_admin_token(app)).get('/v1/auth/users').get_json()['users'] if user['username'] == 'kim')
    assert kim['reset_requested_at'], 'administrators see the pending request'
    assert anonymous.post('/v1/auth/password/reset', json={'token': token, 'password': 'short'}).status_code == 400
    done = anonymous.post('/v1/auth/password/reset', json={'token': token, 'password': 'brand-new-pass-1'})
    assert done.status_code == 200 and done.get_json()['username'] == 'kim'
    assert anonymous.post('/v1/auth/password/reset', json={'token': token, 'password': 'another-pass-2'}).status_code == 401, 'links work once'
    assert signed_in(app, session).get('/v1/auth/me').status_code == 401, 'resetting signs the user out everywhere'
    assert anonymous.post('/v1/auth/login', json={'username': 'kim', 'password': 'brand-new-pass-1'}).status_code == 200
    assert anonymous.post('/v1/auth/password/reset', json={'token': 'made-up', 'password': 'brand-new-pass-1'}).status_code == 401


def setup_admin_token(app):
    return app.test_client().post('/v1/auth/login', json={'username': ADMIN['username'], 'password': ADMIN['password']}).get_json()['token']


def test_reset_links_expire(tmp_path):
    from datetime import datetime, timedelta, timezone
    users = AuthStore(ResearchStore(str(tmp_path / 'expire.sqlite3')))
    user = users.create({'username': 'lee', 'password': 'password-123'})
    token = users.start_reset(user['id'])
    with users.store.connect() as db:
        db.execute('UPDATE password_resets SET expires_at=?', ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
    from quanterm.auth.store import AuthError
    with pytest.raises(AuthError):
        users.finish_reset(token, 'brand-new-pass-1')
