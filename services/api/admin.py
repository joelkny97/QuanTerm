"""Flask-Admin console at ``/admin``: users, roles and sessions for administrators.

It is the same sign-in as the app (Flask-Login ``current_user`` from the session token) and needs ``users.manage``;
``auth.install`` redirects signed-out browsers to the app's sign-in page first. Every change goes through ``AuthStore``,
so the console keeps the same rules as the app's Users & roles page: Argon2id passwords, at least one active admin, no
deleting or deactivating yourself, sign-out everywhere after a password change. Forms carry a CSRF token (``SecureForm``).
The very first administrator is still created with ``python -m quanterm.auth``.
"""
from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from urllib.parse import quote

from flask import Flask, abort, flash, g, redirect, request
from flask_admin import Admin, AdminIndexView, BaseView, expose
from flask_admin.actions import action
from flask_admin.form import SecureForm
from flask_admin.menu import MenuLink
from flask_admin.model import BaseModelView
from flask_login import current_user
from wtforms import BooleanField, Form, PasswordField, SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional as Blank

from quanterm.auth import ownership
from quanterm.auth.roles import ROLE_ORDER, ROLES
from quanterm.auth.store import AuthStore

ROLE_CHOICES = [(name, f"{name} — {ROLES[name]['description']}") for name in ROLE_ORDER]


class _AdminsOnly:
    def is_accessible(self) -> bool:
        return bool(current_user.is_authenticated and current_user.can('users.manage'))

    def inaccessible_callback(self, name: str, **kwargs: Any) -> Any:
        abort(403)


class _StoreView(_AdminsOnly, BaseModelView):
    """A model view over plain records (dicts from ``AuthStore``) instead of an ORM."""
    form_base_class = SecureForm
    can_set_page_size = True
    page_size = 50

    def __init__(self, users: AuthStore, name: str, endpoint: str) -> None:
        self.users = users
        super().__init__(SimpleNamespace, name=name, endpoint=endpoint)

    def records(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_pk_value(self, model: Any) -> str:
        return model.id

    def scaffold_list_columns(self) -> List[str]:
        return list(self.column_list or [])

    def scaffold_sortable_columns(self) -> Dict[str, str]:
        return {name: name for name in self.column_list or []}

    def init_search(self) -> bool:
        return bool(self.column_searchable_list)

    def scaffold_filters(self, name: str) -> None:
        return None

    def scaffold_list_form(self, widget: Any = None, validators: Any = None) -> None:
        return None

    def get_list(self, page: Optional[int], sort_field: Optional[str], sort_desc: bool, search: Optional[str], filters: Any,
                 page_size: Optional[int] = None) -> Tuple[int, List[Any]]:
        rows = self.records()
        if search:
            text = search.strip().lower()
            rows = [row for row in rows if any(text in str(row.get(column) or '').lower() for column in self.column_searchable_list)]
        if sort_field:
            rows.sort(key=lambda row: (row.get(sort_field) is None, str(row.get(sort_field) or '')), reverse=bool(sort_desc))
        size = page_size or self.page_size
        start = (page or 0) * size if size else 0
        window = rows[start:start + size] if size else rows
        return len(rows), [SimpleNamespace(**row) for row in window]

    def get_one(self, id: str) -> Optional[Any]:
        found = next((row for row in self.records() if row['id'] == id), None)
        return SimpleNamespace(**found) if found else None

    def _guard(self, work: Any) -> bool:
        try:
            work()
            return True
        except (ValueError, KeyError) as exc:
            flash(str(exc.args[0] if isinstance(exc, KeyError) and exc.args else exc), 'error')
            return False


class UserForm(Form):
    username = StringField('Username', validators=[DataRequired(), Length(2, 32)], description='Lowercase letters, numbers, dot, dash or underscore')
    display_name = StringField('Display name', validators=[Blank(), Length(max=60)])
    email = StringField('Email', validators=[Blank(), Length(max=120)])
    role = SelectField('Role', choices=ROLE_CHOICES, default='researcher')
    is_active = BooleanField('Active', default=True)
    password = PasswordField('Password', validators=[DataRequired()], description='At least 10 characters, not only letters or only digits')


class UserEditForm(Form):
    display_name = StringField('Display name', validators=[Blank(), Length(max=60)])
    email = StringField('Email', validators=[Blank(), Length(max=120)])
    role = SelectField('Role', choices=ROLE_CHOICES)
    is_active = BooleanField('Active')
    password = PasswordField('New password', validators=[Blank()], description='Leave blank to keep the current one; setting one signs the user out everywhere')


class UsersView(_StoreView):
    column_list = ('username', 'display_name', 'email', 'role', 'is_active', 'saved_items', 'last_login_at', 'created_at')
    column_searchable_list = ('username', 'display_name', 'email', 'role')
    column_labels = {'is_active': 'Active', 'saved_items': 'Saved items', 'last_login_at': 'Last sign-in', 'created_at': 'Created'}
    column_details_list = column_list + ('permissions', 'id')
    can_view_details = True

    def records(self) -> List[Dict[str, Any]]:
        return [{**user, 'permissions': ', '.join(user['permissions']), 'saved_items': sum(ownership.counts(self.users.store, user['id']).values())}
                for user in self.users.users()]

    def scaffold_form(self) -> type:
        return type('SecureUserForm', (self.form_base_class,), dict(UserForm.__dict__))

    def get_create_form(self) -> type:
        return self.scaffold_form()

    def get_edit_form(self) -> type:
        return type('SecureUserEditForm', (self.form_base_class,), dict(UserEditForm.__dict__))

    def create_model(self, form: Any) -> Any:
        made: Dict[str, Any] = {}

        def create() -> None:
            made.update(self.users.create({key: getattr(form, key).data for key in ('username', 'display_name', 'email', 'role', 'password')},
                                          active=bool(form.is_active.data)))
        return self.get_one(made['id']) if self._guard(create) else False

    def update_model(self, form: Any, model: Any) -> bool:
        payload = {key: getattr(form, key).data for key in ('display_name', 'email', 'role', 'is_active')}
        if form.password.data:
            payload['password'] = form.password.data
        return self._guard(lambda: self.users.update(model.id, payload, acting=g.user))

    def delete_model(self, model: Any) -> bool:
        """Deletes the account and everything it saved (as the app's Users page does by default)."""
        return self._guard(lambda: self.users.delete(model.id, acting=g.user))

    def _each(self, ids: List[str], work: Any, done: str) -> None:
        changed = sum(self._guard(lambda key=key: work(key)) for key in ids)
        if changed:
            flash(done.format(n=changed), 'success')

    @action('activate', 'Activate')
    def action_activate(self, ids: List[str]) -> None:
        self._each(ids, lambda key: self.users.update(key, {'is_active': True}, acting=g.user), 'Activated {n} account(s).')

    @action('deactivate', 'Deactivate', 'Deactivate the selected accounts and sign them out?')
    def action_deactivate(self, ids: List[str]) -> None:
        self._each(ids, lambda key: self.users.update(key, {'is_active': False}, acting=g.user), 'Deactivated {n} account(s).')

    @action('sign_out', 'Sign out everywhere', 'End every session of the selected accounts?')
    def action_sign_out(self, ids: List[str]) -> None:
        self._each(ids, self.users.sign_out_everywhere, 'Signed out {n} account(s) everywhere.')


class RolesView(_StoreView):
    """Read-only: roles and permissions are defined in quanterm/auth/roles.py and re-seeded on every start."""
    column_list = ('name', 'description', 'users', 'permissions')
    column_searchable_list = ('name', 'permissions')
    can_create = can_edit = can_delete = False
    action_disallowed_list = ['delete']

    def records(self) -> List[Dict[str, Any]]:
        everyone = self.users.users()
        return [{'id': role['name'], 'name': role['name'], 'description': role['description'], 'permissions': ', '.join(role['permissions']),
                 'users': sum(1 for user in everyone if user['role'] == role['name'])} for role in self.users.roles()]

    def scaffold_form(self) -> type:
        return self.form_base_class


class SessionsView(_StoreView):
    """Active sign-ins. Deleting one signs that browser out; the token itself is never stored or shown."""
    column_list = ('username', 'created_at', 'last_seen_at', 'expires_at', 'user_agent')
    column_searchable_list = ('username', 'user_agent')
    column_labels = {'created_at': 'Signed in', 'last_seen_at': 'Last seen', 'expires_at': 'Expires', 'user_agent': 'Browser'}
    column_default_sort = ('last_seen_at', True)
    can_create = can_edit = False

    def records(self) -> List[Dict[str, Any]]:
        return [{**session, 'id': session['key']} for session in self.users.sessions()]

    def scaffold_form(self) -> type:
        return self.form_base_class

    def delete_model(self, model: Any) -> bool:
        return self._guard(lambda: self.users.revoke(model.id))


class ConsoleHome(_AdminsOnly, AdminIndexView):
    def __init__(self, users: AuthStore) -> None:
        self.users = users
        super().__init__(name='Overview', url='/admin', template='admin/quanterm_index.html')

    @expose('/')
    def index(self) -> str:
        everyone = self.users.users()
        return self.render(self._template, me=g.user, total=len(everyone), active=sum(1 for user in everyone if user['is_active']),
                           by_role={name: sum(1 for user in everyone if user['role'] == name) for name in ROLE_ORDER},
                           sessions=len(self.users.sessions()), resets=len(self.users.reset_requested()))


class TracingForm(SecureForm):
    enabled = BooleanField('Trace assistant runs', description='Off by default. Questions, gathered data and answers are sent to your Langfuse, with emails and keys masked.')
    host = StringField('Langfuse host (internal)', validators=[Blank(), Length(max=500)], description='Where the API sends traces, e.g. http://langfuse-web:3000 in Docker')
    public_key = StringField('Public key', validators=[Blank(), Length(max=500)])
    secret_key = PasswordField('Secret key', validators=[Blank(), Length(max=500)], description='Stored encrypted and never shown again; leave blank to keep the saved one')
    gate_url = StringField('Gate URL (browser)', validators=[Blank(), Length(max=500)], description='The tracing gate admins open, e.g. http://127.0.0.1:3100')


class TracingView(_AdminsOnly, BaseView):
    """Tracing settings and the only way to open Langfuse: a single-use ticket for the admin-gated proxy."""

    def __init__(self, users: AuthStore) -> None:
        from quanterm.tracing.gate import TracingGate
        from quanterm.tracing.langfuse import Tracer
        from quanterm.tracing.settings import TracingSettings
        self.settings = TracingSettings(users.store)
        self.gate = TracingGate(users.store, users)
        self.tracer = Tracer(self.settings)
        super().__init__(name='Settings', category='Tracing', endpoint='tracing', url='tracing')

    @expose('/', methods=['GET', 'POST'])
    def index(self) -> Any:
        current = self.settings.public()
        form = TracingForm(request.form if request.method == 'POST' else None, data={key: current.get(key) for key in ('enabled', 'host', 'public_key', 'gate_url')})
        result = None
        if request.method == 'POST' and form.validate():
            action = request.form.get('action', 'save')
            try:
                if action == 'clear':
                    current = self.settings.clear_secret()
                    flash('Removed the saved secret key.', 'success')
                else:
                    current = self.settings.update({key: getattr(form, key).data for key in ('enabled', 'host', 'public_key', 'secret_key', 'gate_url')},
                                                   by=(g.get('user') or {}).get('username'))
                    flash('Tracing settings saved.', 'success')
                if action == 'test':
                    result = self.tracer.test()
            except ValueError as exc:
                flash(str(exc), 'error')
        elif request.method == 'POST':
            flash('The form expired; try again.', 'error')
        return self.render('admin/quanterm_tracing.html', form=form, current=current, result=result)

    @expose('/open')
    def open(self) -> Any:
        """Issue a ticket tied to this admin's current app session and send the browser through the gate."""
        from .auth import token_from
        current = self.settings.current()
        user = g.get('user') or {}
        next_path = request.args.get('next') or '/'
        ticket = self.gate.issue_ticket(user.get('id', 'local'), token_from(request) if user.get('id') != 'local' else None, next_path)
        from quanterm.tracing.gate import safe_next
        return redirect(f"{current['gate_url'].rstrip('/')}/_qt/enter?ticket={quote(ticket)}&next={quote(safe_next(next_path), safe='')}")


class AssistantForm(SecureForm):
    mode = SelectField('Mode', choices=[('orchestrated', 'A only: orchestrated specialists'), ('single', 'B only: original single graph'),
                                        ('ab', 'A/B: split conversations between A and B')])
    b_share = StringField('Share of conversations sent to B (%)', validators=[Blank(), Length(max=3)], description='Used in A/B mode; each conversation keeps its variant')


class AssistantView(_AdminsOnly, BaseView):
    """A/B mode for the assistant: which implementation answers, and how the two compare on saved conversations."""

    def __init__(self, users: AuthStore) -> None:
        from quanterm.llm.variants import AssistantSettings
        self.store = users.store
        self.settings = AssistantSettings(users.store)
        super().__init__(name='Assistant A/B', endpoint='assistant_ab', url='assistant')

    @expose('/', methods=['GET', 'POST'])
    def index(self) -> Any:
        from quanterm.llm.variants import results
        current = self.settings.current()
        form = AssistantForm(request.form if request.method == 'POST' else None, data={'mode': current['mode'], 'b_share': str(current['b_share'])})
        if request.method == 'POST':
            if form.validate():
                try:
                    current = self.settings.update(mode=form.mode.data, b_share=form.b_share.data or None, by=(g.get('user') or {}).get('username'))
                    flash('Assistant mode saved. New conversations use it; existing ones keep their variant.', 'success')
                except ValueError as exc:
                    flash(str(exc), 'error')
            else:
                flash('The form expired; try again.', 'error')
        return self.render('admin/quanterm_assistant.html', form=form, current=current, rows=results(self.store))


def install_console(app: Flask, users: AuthStore) -> Admin:
    if not app.secret_key:  # signs the console's CSRF cookie; derived from the server secret so it survives restarts
        from quanterm.core.secrets import _key
        app.secret_key = hmac.new(_key(), b'quanterm-admin-console-csrf', hashlib.sha256).hexdigest()
    app.config.update(SESSION_COOKIE_NAME='qt_admin_csrf', SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
    console = Admin(app, name='QuanTerm admin', template_mode='bootstrap4', index_view=ConsoleHome(users))
    console.add_view(UsersView(users, 'Users', 'admin_users'))
    console.add_view(RolesView(users, 'Roles', 'admin_roles'))
    console.add_view(SessionsView(users, 'Sessions', 'admin_sessions'))
    console.add_view(AssistantView(users))
    console.add_view(TracingView(users))
    console.add_link(MenuLink('Open Langfuse ↗', url='/admin/tracing/open', category='Tracing'))
    console.add_link(MenuLink('Users & roles in QuanTerm', url='/settings/users'))
    console.add_link(MenuLink('Back to QuanTerm', url='/'))
    return console
