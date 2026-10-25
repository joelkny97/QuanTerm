"""Flask-Admin console at /admin: same sign-in as the app (Flask-Login), administrators only, CSRF on every form."""
from __future__ import annotations

import re

import pytest

from quanterm.storage import ResearchStore
from services.api import create_app
from tests.test_users import add_user, setup_admin


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANTERM_AUTH', 'on')
    return create_app(store=ResearchStore(str(tmp_path / 'console.sqlite3')))


def browser(app, token=None):
    client = app.test_client()
    if token:
        client.set_cookie('qt_session', token)  # the app's HttpOnly session cookie, shared via the Next /admin proxy
    return client


def csrf(client, path):
    page = client.get(path)
    assert page.status_code == 200, page.data[:300]
    return re.search(rb'name="csrf_token" type="hidden" value="([^"]+)"', page.data).group(1).decode()


def test_signed_out_browsers_go_to_sign_in_and_non_admins_are_refused(app):
    admin = setup_admin(app)
    researcher = add_user(app, admin, 'rita', 'researcher')
    response = browser(app).get('/admin/admin_users/')
    assert response.status_code == 302 and response.headers['Location'].startswith('/login?next=/admin/admin_users/')
    assert browser(app, researcher).get('/admin/').status_code == 403
    assert browser(app, researcher).post('/admin/admin_users/delete/', data={'id': 'x'}).status_code == 403
    home = browser(app, admin).get('/admin/')
    assert home.status_code == 200 and b'Signed in as' in home.data and b'Ada Admin' in home.data
    assert browser(app).get('/admin/static/bootstrap/bootstrap4/css/bootstrap.min.css').status_code == 200


def test_admins_create_edit_and_delete_users_through_the_store_rules(app):
    admin = setup_admin(app)
    client = browser(app, admin)
    users = app.extensions['users']
    token = csrf(client, '/admin/admin_users/new/')
    assert client.post('/admin/admin_users/new/', data={'username': 'nina', 'password': 'short', 'role': 'analyst', 'is_active': 'y'}).status_code == 200
    assert not any(user['username'] == 'nina' for user in users.users())  # no CSRF token: rejected
    made = client.post('/admin/admin_users/new/', data={'csrf_token': token, 'username': 'nina', 'password': 'password-123', 'role': 'analyst', 'is_active': 'y'})
    assert made.status_code == 302
    nina = next(user for user in users.users() if user['username'] == 'nina')
    assert nina['role'] == 'analyst' and nina['is_active']
    assert client.post('/v1/auth/login', json={'username': 'nina', 'password': 'password-123'}).status_code == 200

    token = csrf(client, f"/admin/admin_users/edit/?id={nina['id']}")
    client.post(f"/admin/admin_users/edit/?id={nina['id']}", data={'csrf_token': token, 'role': 'developer', 'display_name': 'Nina', 'email': ''})
    assert users.get(nina['id'])['role'] == 'developer' and not users.get(nina['id'])['is_active']

    me = next(user for user in users.users() if user['username'] == 'ada')
    token = csrf(client, '/admin/admin_users/')
    refused = client.post('/admin/admin_users/delete/', data={'csrf_token': token, 'id': me['id']}, follow_redirects=True)
    assert b'you cannot delete yourself' in refused.data and users.get(me['id'])
    client.post('/admin/admin_users/delete/', data={'csrf_token': token, 'id': nina['id']})
    assert all(user['username'] != 'nina' for user in users.users())


def test_sessions_can_be_revoked_and_roles_are_read_only(app):
    admin = setup_admin(app)
    researcher = add_user(app, admin, 'rita', 'researcher')
    client = browser(app, admin)
    users = app.extensions['users']
    roles = client.get('/admin/admin_roles/')
    assert roles.status_code == 200 and b'users.manage' in roles.data and b'/admin/admin_roles/new/' not in roles.data
    listing = client.get('/admin/admin_sessions/')
    assert b'rita' in listing.data and researcher.encode() not in listing.data  # only hashes are stored; the token never shows
    key = next(session['key'] for session in users.sessions() if session['username'] == 'rita')
    client.post('/admin/admin_sessions/delete/', data={'csrf_token': csrf(client, '/admin/admin_sessions/'), 'id': key})
    assert browser(app, researcher).get('/v1/auth/me').status_code == 401
