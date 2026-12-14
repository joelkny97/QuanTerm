"""User-owned tables: the ``owner_id`` column, migrating older databases, and claiming, counting or deleting a user's data.

Saved work belongs to a user: runs, books, datasets, the watchlist, research sessions and results, strategies, models,
forecasts, armed signals, balance sheets, notebooks and jobs. Market data stays shared: quotes, the bar history cache,
SEC documents, news, options metrics, embeddings and the universe graph.

``owner_id`` holds the ``users.id`` of the owner (``local`` when authentication is off). Older databases get the column
added in place; rows that predate users have ``owner_id`` NULL until ``claim_unowned`` gives them to the first admin.
"""
from __future__ import annotations

from typing import Any, Dict, List

OWNED_TABLES: List[str] = [
    'runs', 'portfolio_books', 'order_books', 'datasets', 'tickers', 'multi_books', 'paper_backtests', 'research_sessions',
    'research_results', 'strategy_definitions', 'models', 'forecast_runs', 'armed_strategies', 'live_signals', 'balance_sheets',
    'balance_snapshots', 'notebooks', 'notebook_runtimes', 'jobs', 'llm_feedback', 'llm_turns', 'llm_threads',
]
SHARED_TABLES: List[str] = ['quotes', 'bars', 'coverage', 'documents', 'news_items', 'news_mentions', 'news_fetches', 'options_metrics',
                            'llm_embeddings', 'live_chart_history', 'settings']


def _columns(db: Any, store: Any, table: str) -> List[str]:
    if getattr(store, 'postgres', False):
        return [row[0] for row in db.execute('SELECT column_name FROM information_schema.columns WHERE table_name=?', (table,)).fetchall()]
    return [row[1] for row in db.execute(f'PRAGMA table_info({table})').fetchall()]


def _exists(db: Any, store: Any, table: str) -> bool:
    if getattr(store, 'postgres', False):
        return db.execute('SELECT 1 FROM information_schema.tables WHERE table_name=?', (table,)).fetchone() is not None
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def ensure(store: Any, db: Any, table: str) -> None:
    """Adds ``owner_id`` (and its index) to an owned table that predates users. Safe to call on every start."""
    if table not in OWNED_TABLES:
        raise ValueError(f'{table} is not a user-owned table')
    if 'owner_id' not in _columns(db, store, table):
        db.execute(f'ALTER TABLE {table} ADD COLUMN owner_id TEXT')
    db.execute(f'CREATE INDEX IF NOT EXISTS {table}_owner ON {table} (owner_id)')


def ensure_watchlist(store: Any, db: Any) -> None:
    """The watchlist key becomes (owner_id, symbol, source) so every user has their own list."""
    ensure(store, db, 'tickers')
    if getattr(store, 'postgres', False):
        keys = [row[0] for row in db.execute(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = 'tickers'::regclass AND i.indisprimary").fetchall()]
        if 'owner_id' not in keys:
            db.execute("UPDATE tickers SET owner_id='local' WHERE owner_id IS NULL")
            db.execute('ALTER TABLE tickers DROP CONSTRAINT IF EXISTS tickers_pkey')
            db.execute('ALTER TABLE tickers ALTER COLUMN owner_id SET NOT NULL')
            db.execute('ALTER TABLE tickers ADD PRIMARY KEY (owner_id, symbol, source)')
        return
    sql = (db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='tickers'").fetchone() or [''])[0] or ''
    if 'PRIMARY KEY(owner_id' not in sql.replace(' ', '').replace('PRIMARYKEY', 'PRIMARY KEY'):
        db.execute('CREATE TABLE tickers_owned (owner_id TEXT NOT NULL, symbol TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL, '
                   'PRIMARY KEY (owner_id, symbol, source))')
        db.execute("INSERT INTO tickers_owned SELECT COALESCE(owner_id, 'local'), symbol, source, created_at FROM tickers")
        db.execute('DROP TABLE tickers')
        db.execute('ALTER TABLE tickers_owned RENAME TO tickers')
        db.execute('CREATE INDEX IF NOT EXISTS tickers_owner ON tickers (owner_id)')


def claim_unowned(store: Any, user_id: str) -> Dict[str, int]:
    """Gives rows that predate users (owner NULL or the built-in local user) to ``user_id``; used for the first admin."""
    claimed: Dict[str, int] = {}
    with store.connect() as db:
        for table in OWNED_TABLES:
            if not _exists(db, store, table) or 'owner_id' not in _columns(db, store, table):
                continue
            if table == 'tickers':
                # Keep the new owner's list if it already has the symbol.
                db.execute("DELETE FROM tickers WHERE owner_id IN ('local') AND EXISTS (SELECT 1 FROM tickers t WHERE t.owner_id=? "
                           'AND t.symbol=tickers.symbol AND t.source=tickers.source)', (user_id,))
            cursor = db.execute(f"UPDATE {table} SET owner_id=? WHERE owner_id IS NULL OR owner_id='local'", (user_id,))
            if cursor.rowcount:
                claimed[table] = cursor.rowcount
    return claimed


def counts(store: Any, user_id: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    with store.connect() as db:
        for table in OWNED_TABLES:
            if _exists(db, store, table) and 'owner_id' in _columns(db, store, table):
                found = db.execute(f'SELECT COUNT(*) FROM {table} WHERE owner_id=?', (user_id,)).fetchone()[0]
                if found:
                    out[table] = int(found)
    return out


def delete_owned(store: Any, user_id: str) -> Dict[str, int]:
    """Deletes everything a user owns, children before parents, plus their model files. Returns rows deleted per table."""
    from quanterm.ml.registry import _path
    deleted: Dict[str, int] = {}
    order = ['live_signals', 'armed_strategies', 'balance_snapshots', 'balance_sheets', 'portfolio_books', 'order_books', 'runs', 'multi_books',
             'paper_backtests', 'research_results', 'research_sessions', 'strategy_definitions', 'forecast_runs', 'datasets', 'tickers',
             'notebooks', 'notebook_runtimes', 'jobs', 'llm_feedback', 'llm_turns', 'llm_threads', 'models']
    with store.connect() as db:
        if _exists(db, store, 'models') and 'owner_id' in _columns(db, store, 'models'):
            for (key,) in db.execute('SELECT id FROM models WHERE owner_id=?', (user_id,)).fetchall():
                try:
                    path = _path(key)
                    if path.exists():
                        path.unlink()
                except ValueError:
                    pass
        if _exists(db, store, 'llm_threads'):  # the assistant's checkpoints are keyed by thread, not owner
            from quanterm.llm.agent.memory import delete_checkpoints
            delete_checkpoints(db, store, [row[0] for row in db.execute('SELECT id FROM llm_threads WHERE owner_id=?', (user_id,)).fetchall()])
        for table in order:
            if _exists(db, store, table) and 'owner_id' in _columns(db, store, table):
                cursor = db.execute(f'DELETE FROM {table} WHERE owner_id=?', (user_id,))
                if cursor.rowcount:
                    deleted[table] = cursor.rowcount
    return deleted
