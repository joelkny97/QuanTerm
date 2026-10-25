"""User administration and clean-slate resets from the command line.

    python -m quanterm.auth status
    python -m quanterm.auth create-user ada --role admin [--display-name "Ada"] [--email a@x.io]   (prompts for the password)
    printf '%s\n' "$PASSWORD" | python -m quanterm.auth create-user ada --role admin --password-stdin --if-missing   (scripts, CI)
    python -m quanterm.auth list-users
    python -m quanterm.auth set-role bob analyst
    python -m quanterm.auth reset-password bob
    python -m quanterm.auth deactivate bob | activate bob
    python -m quanterm.auth delete-user bob [--keep-data]
    python -m quanterm.auth reset [--include-market-data] --yes

``reset`` deletes every user and everything they saved: the research database (users, sessions, runs, books, datasets,
research, models, forecasts, signals, balance sheets, notebooks, jobs), the ledger database and the model, bulk-download
and notebook folders. ``--include-market-data`` also deletes the shared caches (price history, SEC documents, the
universe graph). Sample data in ``artifacts/real-data`` and strategy code in ``user_strategies`` are never touched.
Stop the API, workers and ledger first. Uses the same settings as the API (``.env``: ``QUANTERM_DB_PATH`` or
``DATABASE_URL``, ``QUANTERM_LEDGER_DB_PATH``, …).
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import sys
from pathlib import Path
from typing import Any, List, Tuple

ROOT = Path(__file__).resolve().parents[2]


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / '.env')
    except ImportError:
        pass


def _database_url() -> str:
    return os.environ.get('DATABASE_URL') or os.environ.get('QUANTERM_DB_PATH', str(ROOT / 'artifacts/quanterm.sqlite3'))


def _users():
    from quanterm.auth.store import AuthStore
    from quanterm.storage import ResearchStore
    return AuthStore(ResearchStore(_database_url()))


def _find(users, username: str) -> dict:
    for user in users.users():
        if user['username'] == username.lower():
            return user
    raise SystemExit(f'no user named {username}')


def _password(prompt: str = 'Password: ') -> str:
    first = getpass.getpass(prompt)
    if getpass.getpass('Repeat: ') != first:
        raise SystemExit('the passwords do not match')
    return first


def _paths(include_market: bool) -> List[Tuple[str, Path]]:
    db = _database_url()
    out: List[Tuple[str, Path]] = []
    if not db.startswith(('postgres://', 'postgresql://')):
        base = Path(db).expanduser()
        out += [('research database', base), ('research database WAL', Path(f'{base}-wal')), ('research database index', Path(f'{base}-shm'))]
    ledger = Path(os.environ.get('QUANTERM_LEDGER_DB_PATH', str(ROOT / 'artifacts/ledger.sqlite3'))).expanduser()
    out += [('ledger database', ledger), ('ledger WAL', Path(f'{ledger}-wal')), ('ledger index', Path(f'{ledger}-shm')),
            ('saved models', Path(os.environ.get('QUANTERM_MODEL_DIR') or ROOT / 'artifacts/models')),
            ('bulk downloads', Path(os.environ.get('QUANTERM_BULK_DIR') or ROOT / 'artifacts/bulk')),
            ('notebook files', Path(os.environ.get('QUANTERM_NOTEBOOK_DIR') or ROOT / 'artifacts/notebooks')),
            ('notebook token key', Path(os.environ.get('QUANTERM_SECRET_KEY_FILE') or ROOT / 'artifacts/.secret-key'))]
    if include_market:
        cache = Path(os.environ.get('QUANTERM_HISTORY_CACHE', str(ROOT / 'artifacts/history_cache.sqlite3'))).expanduser()
        out += [('price history and SEC document cache', cache), ('cache WAL', Path(f'{cache}-wal')), ('cache index', Path(f'{cache}-shm')),
                ('universe graph', Path(os.environ.get('QUANTERM_GRAPH_PATH', str(ROOT / 'artifacts/graph.kuzu'))).expanduser())]
    return out


def _drop_postgres(include_market: bool) -> List[str]:
    from quanterm.auth.ownership import OWNED_TABLES, SHARED_TABLES
    from quanterm.storage import ResearchStore
    store = ResearchStore(_database_url())
    tables = OWNED_TABLES + ['user_sessions', 'users', 'role_permissions', 'roles', 'permissions'] + (SHARED_TABLES if include_market else [])
    with store.connect() as db:
        for table in tables:
            db.execute(f'DROP TABLE IF EXISTS {table} CASCADE')
    return tables


def reset(include_market: bool, confirmed: bool) -> int:
    targets = [(label, path) for label, path in _paths(include_market) if path.exists()]
    postgres = _database_url().startswith(('postgres://', 'postgresql://'))
    print('This deletes every user and all saved work' + (', plus the shared market-data caches' if include_market else '') + ':')
    for label, path in targets:
        print(f'  - {label}: {path}')
    if postgres:
        print('  - Postgres tables for users and saved work in DATABASE_URL' + (' and the shared market data' if include_market else ''))
    if not targets and not postgres:
        print('  (nothing to delete)')
        return 0
    if not confirmed:
        print('\nNothing was deleted. Stop the API, workers and ledger, then run again with --yes.')
        return 1
    for label, path in targets:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    if postgres:
        _drop_postgres(include_market)
    print('\nDone. Start the API again, open the app and create the first admin (or run: python -m quanterm.auth create-user <name> --role admin).')
    return 0


def main(argv: List[str] = None) -> int:
    _load_env()
    parser = argparse.ArgumentParser(prog='python -m quanterm.auth', description='QuanTerm users and clean-slate resets')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status', help='sign-in setting, database and user count')
    create = commands.add_parser('create-user', help='create a user (prompts for the password)')
    create.add_argument('username')
    create.add_argument('--role', default='researcher', choices=['admin', 'developer', 'researcher', 'analyst'])
    create.add_argument('--display-name')
    create.add_argument('--email')
    create.add_argument('--password-stdin', action='store_true', help='read the password from standard input (scripts) instead of prompting')
    create.add_argument('--if-missing', action='store_true', help='do nothing if the username already exists')
    commands.add_parser('list-users', help='list users, roles and status')
    role = commands.add_parser('set-role', help="change a user's role")
    role.add_argument('username')
    role.add_argument('role', choices=['admin', 'developer', 'researcher', 'analyst'])
    password = commands.add_parser('reset-password', help="set a user's password (signs them out everywhere)")
    password.add_argument('username')
    for name in ('deactivate', 'activate'):
        commands.add_parser(name, help=f'{name} a user').add_argument('username')
    delete = commands.add_parser('delete-user', help='delete a user and, unless --keep-data, everything they saved')
    delete.add_argument('username')
    delete.add_argument('--keep-data', action='store_true')
    wipe = commands.add_parser('reset', help='delete all users and saved work for a clean slate')
    wipe.add_argument('--include-market-data', action='store_true', help='also delete the shared price, SEC and graph caches')
    wipe.add_argument('--yes', action='store_true', help='actually delete (without it, only lists what would go)')
    args = parser.parse_args(argv)

    if args.command == 'reset':
        return reset(args.include_market_data, args.yes)
    users = _users()
    if args.command == 'status':
        print(f"sign-in: {'off (QUANTERM_AUTH=off)' if os.environ.get('QUANTERM_AUTH', 'on').lower() in ('off', '0', 'false', 'no') else 'on'}")
        print(f'database: {_database_url()}')
        print(f'users: {users.count()}' + ('  (open the app to create the first admin)' if users.count() == 0 else ''))
    elif args.command == 'create-user':
        if args.if_missing and any(user['username'] == args.username.lower() for user in users.users()):
            print(f'{args.username} already exists')
            return 0
        first = users.count() == 0
        secret = sys.stdin.readline().rstrip('\n') if args.password_stdin else _password()
        user = users.create({'username': args.username, 'role': args.role, 'display_name': args.display_name, 'email': args.email,
                             'password': secret}, claim=first and args.role == 'admin')
        print(f"created {user['username']} ({user['role']})" + ('; data saved before users existed now belongs to them' if first and args.role == 'admin' else ''))
    elif args.command == 'list-users':
        for user in users.users():
            print(f"{user['username']:<20} {user['role']:<11} {'active' if user['is_active'] else 'inactive':<9} {user['display_name']}  (last sign-in {user['last_login_at'] or 'never'})")
    elif args.command == 'set-role':
        print(users.update(_find(users, args.username)['id'], {'role': args.role})['role'])
    elif args.command == 'reset-password':
        users.update(_find(users, args.username)['id'], {'password': _password('New password: ')})
        print('password changed; the user was signed out everywhere')
    elif args.command in ('deactivate', 'activate'):
        users.update(_find(users, args.username)['id'], {'is_active': args.command == 'activate'})
        print(f'{args.username} {args.command}d')
    elif args.command == 'delete-user':
        result = users.delete(_find(users, args.username)['id'], keep_data=args.keep_data)
        print(f"deleted {args.username}; rows removed: {result['data_deleted'] or 'none'}")
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except ValueError as exc:
        sys.exit(f'error: {exc}')
