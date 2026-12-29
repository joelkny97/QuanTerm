"""Sign-in, users and per-route permissions for the API.

Every request is resolved to a user before it runs. Flask-Login's request loader turns the session token
(``Authorization: Bearer <token>``, which the Next.js proxy fills from its HttpOnly cookie, or the ``qt_session`` cookie
itself) into ``current_user``; its public record becomes ``g.user`` and the per-request owner that stores scope saved
work by. The Flask-Admin console at ``/admin`` uses the same sign-in and needs ``users.manage``. Public routes (health, sign-in, the market home page's data) need no session; everything else needs one, and
routes that change things need the permission listed in ``RULES``. Public sign-in, sign-up and password reset never
mention administrators; the first administrator is created with the admin console (``python -m quanterm.auth``) and
administrators manage every account from the Users page.

``QUANTERM_AUTH=off`` runs single-user: every request acts as the built-in ``local`` admin (tests and scripts).
"""
from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from urllib.parse import quote

from flask import Blueprint, Flask, Response, g, jsonify, redirect, request
from flask_login import LoginManager, UserMixin, current_user

from quanterm.auth.context import LOCAL_USER, reset_user, set_user
from quanterm.auth.roles import PERMISSIONS, ROLE_ORDER, ROLES, SELF_SERVICE_ROLES
from quanterm.auth.store import AuthError, AuthStore

LOCAL_ADMIN = {'id': LOCAL_USER, 'username': 'local', 'display_name': 'Local user', 'email': None, 'role': 'admin', 'is_active': True,
               'permissions': list(PERMISSIONS)}

# Routes anyone may call, signed in or not: health, sign-in and the market home page.
PUBLIC = [
    (('GET',), r'/health'),
    (('GET',), r'/'),
    (('GET',), r'/static/.*'),
    (('GET',), r'/admin/static/.*'),
    (('GET',), r'/v1/tracing/(auth|enter)'),   # the tracing gate's checks; the gate cookie or ticket is the credential
    (('GET',), r'/v1/auth/status'),
    (('POST',), r'/v1/auth/(login|register|password/forgot|password/reset)'),
    (('GET',), r'/v1/markets/(overview|universe|sessions)'),
    (('GET',), r'/v1/instruments/.+'),
]

# (methods, path pattern, permission). The first match wins; unlisted reads need market.read, unlisted writes work.save.
RULES: List[Tuple[Tuple[str, ...], str, str]] = [
    (('GET', 'POST', 'PATCH', 'PUT', 'DELETE'), r'/v1/auth/users(/.*)?', 'users.manage'),
    (('GET',), r'/v1/auth/roles', 'users.manage'),
    (('GET', 'POST'), r'/admin(/.*)?', 'users.manage'),
    (('DELETE',), r'/v1/data/cache', 'shared.delete'),
    (('POST', 'PATCH', 'PUT', 'DELETE'), r'/v1/data-sources(/.*)?', 'sources.manage'),
    (('POST',), r'/v1/(universe/build|llm/ingest)', 'universe.build'),
    (('POST',), r'/v1/(sdk/.*|research/custom.*)', 'code.run'),
    (('GET', 'POST', 'PUT', 'PATCH', 'DELETE'), r'/v1/notebooks(/.*)?', 'code.run'),
    (('POST',), r'/v1/(connectors/.*|data/import)', 'data.import'),
    (('POST',), r'/v1/data/(history|live|quotes|options|actions|stream|bulk)(/.*)?', 'data.fetch'),
    (('POST', 'PATCH', 'DELETE'), r'/v1/signals/armed(/.*)?', 'signals.arm'),
    (('POST',), r'/v1/live-sessions(/.*)?', 'signals.arm'),
    (('POST',), r'/v1/(research/(evaluate|stats|portfolio|frontier)|ml/train|forecasts|events/study|risk/.*)', 'research.run'),
    (('POST',), r'/v1/(backtests(/jobs)?|portfolio-books/[^/]+/backtests|portfolios|jobs/[^/]+/cancel|paper-jobs/[^/]+/cancel|research/jobs/[^/]+/cancel)', 'backtest.run'),
    (('GET', 'POST', 'PATCH', 'PUT', 'DELETE'), r'/v1/(balance-sheets|portfolio-books)(/.*)?', 'portfolio.manage'),
    (('GET', 'POST'), r'/v1/llm/.*', 'assistant.use'),
]
_PUBLIC = [(methods, re.compile(f'^{pattern}$')) for methods, pattern in PUBLIC]
_RULES = [(methods, re.compile(f'^{pattern}$'), permission) for methods, pattern, permission in RULES]


def is_public(method: str, path: str) -> bool:
    return any(method in methods and pattern.match(path) for methods, pattern in _PUBLIC)


def required_permission(method: str, path: str) -> str:
    for methods, pattern, permission in _RULES:
        if method in methods and pattern.match(path):
            return permission
    return 'market.read' if method in ('GET', 'HEAD') else 'work.save'


def auth_enabled(setting: Optional[bool] = None) -> bool:
    if setting is not None:
        return setting
    return os.environ.get('QUANTERM_AUTH', 'on').strip().lower() not in ('off', '0', 'false', 'no')


def signup_mode() -> str:
    """QUANTERM_SIGNUP: open (accounts work at once, the default), approval (an administrator activates them) or off."""
    mode = os.environ.get('QUANTERM_SIGNUP', 'open').strip().lower()
    return mode if mode in ('open', 'approval', 'off') else 'open'


class _Attempts:
    """Sign-up attempts per client address: at most ``limit`` per hour (in memory, per API process)."""

    def __init__(self, limit: int = 10, window: float = 3600) -> None:
        self.limit, self.window, self._seen, self._lock = limit, window, {}, threading.Lock()

    def allow(self, address: str) -> bool:
        now = time.monotonic()
        with self._lock:
            recent = [moment for moment in self._seen.get(address, []) if now - moment < self.window]
            if len(recent) >= self.limit:
                self._seen[address] = recent
                return False
            self._seen[address] = recent + [now]
            return True


def token_from(req: Any) -> Optional[str]:
    header = req.headers.get('Authorization', '')
    if header.lower().startswith('bearer '):
        return header[7:].strip() or None
    return req.cookies.get('qt_session')


class SessionUser(UserMixin):
    """A signed-in account for Flask-Login. ``data`` is the public user record routes read as ``g.user``."""

    def __init__(self, data: Dict[str, Any]) -> None:
        self.data, self.id = data, data['id']

    @property
    def is_active(self) -> bool:
        return bool(self.data.get('is_active', True))

    def can(self, permission: str) -> bool:
        return permission in self.data['permissions']


def _console(path: str) -> bool:
    return path == '/admin' or path.startswith('/admin/')


def install(app: Flask, users: AuthStore, *, enabled: bool) -> None:
    """Resolves the user (Flask-Login) before every request and checks the route's permission."""
    manager = LoginManager(app)
    manager.session_protection = None  # sessions are server-side tokens, not Flask's signed cookie

    @manager.user_loader
    def from_cookie_session(_user_id: str) -> None:
        return None  # nobody signs in through Flask's cookie session; tokens only

    @manager.request_loader
    def from_token(req: Any) -> Optional[SessionUser]:
        if not enabled:
            return SessionUser(LOCAL_ADMIN)
        found = users.user_for_token(token_from(req))
        return SessionUser(found) if found else None

    @app.before_request
    def authenticate() -> Optional[Any]:
        if request.method == 'OPTIONS':
            return None
        g.user = current_user.data if current_user.is_authenticated else None
        g.user_token = set_user(g.user if g.user is not LOCAL_ADMIN else None)
        if is_public(request.method, request.path):
            return None
        if g.user is None:
            if _console(request.path):  # a browser page: send it to the app's sign-in and back
                return redirect(f"{os.environ.get('QUANTERM_APP_URL', '').rstrip('/')}/login?next={quote(request.full_path.rstrip('?'))}")
            return jsonify(error='sign in to continue', code='unauthenticated'), 401
        permission = required_permission(request.method, request.path)
        if permission not in g.user['permissions']:
            if _console(request.path):
                return Response('Only administrators can open the admin console.', 403, mimetype='text/plain')
            return jsonify(error=f"your role ({g.user['role']}) does not allow this ({permission}: {PERMISSIONS[permission]})", code='forbidden',
                           permission=permission), 403
        return None

    @app.teardown_request
    def forget(_exc: Optional[BaseException]) -> None:
        token = g.pop('user_token', None)
        if token is not None:
            reset_user(token)


def auth_routes(users: AuthStore, *, enabled: bool) -> Blueprint:
    api = Blueprint('auth', __name__)
    attempts = _Attempts()

    def body() -> Dict[str, Any]:
        found = request.get_json(silent=True)
        if not isinstance(found, dict):
            raise ValueError('send a JSON object')
        return found

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(AuthError)
    def denied(exc: AuthError):
        return jsonify(error=str(exc), code='unauthenticated'), 401

    @api.errorhandler(KeyError)
    def missing(exc: KeyError):
        return jsonify(error='user not found'), 404

    @api.get('/v1/auth/status')
    def status() -> Response:
        """Whether sign-in is required and how sign-up works. Says nothing about administrators or setup."""
        mode = signup_mode() if enabled else 'off'
        return jsonify(enabled=enabled, user=g.get('user') if g.get('user') else None, signup=mode,
                       signup_roles=[{'name': role, 'description': ROLES[role]['description']} for role in SELF_SERVICE_ROLES] if mode != 'off' else [])

    @api.post('/v1/auth/login')
    def login() -> Response:
        if not enabled:
            return jsonify(user=LOCAL_ADMIN, token=None, expires_at=None)
        data = body()
        user = users.authenticate(data.get('username'), data.get('password'))
        session = users.start_session(user['id'], request.headers.get('User-Agent', ''))
        return jsonify(user=user, **session)

    @api.post('/v1/auth/register')
    def register() -> Tuple[Response, int]:
        """Create your own account with a non-admin role. Open sign-up signs you in; approval sign-up waits for an administrator."""
        mode = signup_mode()
        if not enabled or mode == 'off':
            return jsonify(error='creating accounts is turned off; ask an administrator for one'), 403
        if not attempts.allow(request.remote_addr or 'unknown'):
            return jsonify(error='too many sign-ups from this address; try again later'), 429
        data = body()
        role = data.get('role') or 'researcher'
        if role not in SELF_SERVICE_ROLES:
            raise ValueError(f'choose one of {", ".join(SELF_SERVICE_ROLES)}')
        user = users.create({key: data.get(key) for key in ('username', 'password', 'display_name', 'email')} | {'role': role}, active=mode == 'open')
        if mode == 'approval':
            return jsonify(user=user, pending=True), 201
        return jsonify(user=user, **users.start_session(user['id'], request.headers.get('User-Agent', ''))), 201

    @api.post('/v1/auth/password/forgot')
    def forgot() -> Response:
        """Sends a reset link to the account's email (SMTP), or logs it for the operator. The reply never says whether the account exists."""
        reply = jsonify(sent=True, message='If an account matches, a password reset link is on its way. It works once, for one hour.')
        if not enabled or not attempts.allow(f"reset:{request.remote_addr or 'unknown'}"):
            return reply
        user = users.find(body().get('identifier'))
        if user:
            from quanterm.auth.mail import deliver_reset
            deliver_reset(user, users.start_reset(user['id']))
        return reply

    @api.post('/v1/auth/password/reset')
    def reset_password() -> Response:
        data = body()
        user = users.finish_reset(data.get('token'), data.get('password'))
        return jsonify(reset=True, username=user['username'])

    @api.post('/v1/auth/logout')
    def logout() -> Response:
        users.end_session(token_from(request))
        return jsonify(signed_out=True)

    @api.get('/v1/auth/me')
    def me() -> Response:
        return jsonify(user=g.user)

    @api.patch('/v1/auth/me')
    def update_me() -> Response:
        """Your own display name, email or password (changing the password needs the current one)."""
        if not enabled:
            raise ValueError('sign-in is turned off')
        data = body()
        allowed = {key: data[key] for key in ('display_name', 'email') if key in data}
        if 'password' in data:
            users.authenticate(g.user['username'], data.get('current_password'))
            allowed['password'] = data['password']
        return jsonify(user=users.update(g.user['id'], allowed, acting=g.user))

    @api.get('/v1/auth/roles')
    def roles() -> Response:
        return jsonify(roles=users.roles(), permissions=[{'key': key, 'description': text} for key, text in PERMISSIONS.items()], order=ROLE_ORDER)

    @api.route('/v1/auth/users', methods=['GET', 'POST'])
    def collection() -> Any:
        if request.method == 'POST':
            return jsonify(user=users.create(body())), 201
        from quanterm.auth import ownership
        requested = users.reset_requested()
        return jsonify(users=[{**user, 'data': ownership.counts(users.store, user['id']), 'reset_requested_at': requested.get(user['id'])} for user in users.users()])

    @api.route('/v1/auth/users/<key>', methods=['PATCH', 'DELETE'])
    def one(key: str) -> Response:
        if request.method == 'DELETE':
            return jsonify(users.delete(key, acting=g.user, keep_data=request.args.get('keep_data') == '1'))
        return jsonify(user=users.update(key, body(), acting=g.user))

    @api.delete('/v1/auth/users/<key>/data')
    def wipe(key: str) -> Response:
        """Deletes everything a user saved, keeping the account."""
        from quanterm.auth import ownership
        users.get(key)
        return jsonify(deleted=ownership.delete_owned(users.store, key))

    return api
