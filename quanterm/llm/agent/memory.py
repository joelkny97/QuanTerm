"""Conversation memory: threads, their turns, and the LangGraph checkpointer that carries a thread's state between turns.

- ``llm_threads`` and ``llm_turns`` are user-owned tables (private to the owner, deleted with the user's data). Turns keep
  what the page shows: the question, the answer and how it was reached.
- The checkpointer stores the graph state per thread (``SqliteSaver`` on the research database, or ``PostgresSaver``
  when ``DATABASE_URL`` is Postgres). The state carries a compact ``context`` (last symbols, intent, window, saved
  work), which is how follow-ups like "and MSFT?" are resolved in code; the model never sees the transcript.
- Only the latest checkpoints of a thread are kept (``KEEP_CHECKPOINTS``); turns are what history is read from.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, Dict, List, Optional
from uuid import uuid4

from quanterm.auth.context import owner
from quanterm.storage.research import _now

KEEP_CHECKPOINTS = 20
MAX_TITLE = 80
CHECKPOINT_TABLES = {'sqlite': ('writes', 'checkpoints'), 'postgres': ('checkpoint_writes', 'checkpoint_blobs', 'checkpoints')}

_savers: Dict[str, Any] = {}
_lock = threading.Lock()


def checkpointer(store: Any) -> Any:
    """One saver per database, shared by every request (SqliteSaver serializes its own access)."""
    key = str(getattr(store, 'path', id(store)))
    with _lock:
        if key not in _savers:
            if getattr(store, 'postgres', False):
                from langgraph.checkpoint.postgres import PostgresSaver
                from psycopg.rows import dict_row
                from psycopg_pool import ConnectionPool
                pool = ConnectionPool(store.path, kwargs={'autocommit': True, 'prepare_threshold': 0, 'row_factory': dict_row}, open=True)
                saver = PostgresSaver(pool)
            else:
                from langgraph.checkpoint.sqlite import SqliteSaver
                saver = SqliteSaver(sqlite3.connect(store.path, check_same_thread=False, timeout=10))
            saver.setup()
            _savers[key] = saver
        return _savers[key]


def delete_checkpoints(db: Any, store: Any, thread_ids: List[str]) -> None:
    """Remove every checkpoint row of these threads (called with the user-data deletion's connection)."""
    from quanterm.auth.ownership import _exists
    tables = CHECKPOINT_TABLES['postgres' if getattr(store, 'postgres', False) else 'sqlite']
    for table in tables:
        if _exists(db, store, table):
            for thread_id in thread_ids:
                db.execute(f'DELETE FROM {table} WHERE thread_id=?', (thread_id,))


def prune(store: Any, thread_id: str, keep: int = KEEP_CHECKPOINTS) -> None:
    """Keep the newest ``keep`` checkpoints of a thread (and their pending writes); older ones are not needed to continue."""
    postgres = getattr(store, 'postgres', False)
    writes = 'checkpoint_writes' if postgres else 'writes'
    with store.connect() as db:
        from quanterm.auth.ownership import _exists
        if not _exists(db, store, 'checkpoints'):
            return
        old = [row[0] for row in db.execute('SELECT checkpoint_id FROM checkpoints WHERE thread_id=? ORDER BY checkpoint_id DESC', (thread_id,)).fetchall()][keep:]
        for checkpoint_id in old:
            db.execute('DELETE FROM checkpoints WHERE thread_id=? AND checkpoint_id=?', (thread_id, checkpoint_id))
            if _exists(db, store, writes):
                db.execute(f'DELETE FROM {writes} WHERE thread_id=? AND checkpoint_id=?', (thread_id, checkpoint_id))


class Threads:
    """A user's conversations and their turns."""

    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS llm_threads (id TEXT PRIMARY KEY, owner_id TEXT, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS llm_threads_owner ON llm_threads (owner_id, updated_at)')
            db.execute('CREATE TABLE IF NOT EXISTS llm_turns (id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES llm_threads(id) ON DELETE CASCADE, owner_id TEXT, '
                       'question TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS llm_turns_thread ON llm_turns (thread_id, created_at)')
            from quanterm.auth.ownership import _columns
            if 'trace_id' not in _columns(db, store, 'llm_turns'):
                db.execute('ALTER TABLE llm_turns ADD COLUMN trace_id TEXT')
            if 'variant' not in _columns(db, store, 'llm_threads'):
                db.execute('ALTER TABLE llm_threads ADD COLUMN variant TEXT')

    def create(self, title: Optional[str] = None) -> Dict[str, Any]:
        key, now = uuid4().hex, _now()
        clean = _title(title) or 'New conversation'
        with self.store.connect() as db:
            db.execute('INSERT INTO llm_threads (id, owner_id, title, created_at, updated_at) VALUES (?,?,?,?,?)', (key, owner(), clean, now, now))
        return {'id': key, 'title': clean, 'created_at': now, 'updated_at': now, 'turns': 0}

    def list(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = db.execute('SELECT t.id, t.title, t.created_at, t.updated_at, (SELECT COUNT(*) FROM llm_turns u WHERE u.thread_id=t.id) AS turns '
                              'FROM llm_threads t WHERE t.owner_id=? ORDER BY t.updated_at DESC LIMIT ?', (owner(), limit)).fetchall()
        return [dict(row) for row in rows]

    def get(self, thread_id: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT id, title, created_at, updated_at FROM llm_threads WHERE id=? AND owner_id=?', (thread_id, owner())).fetchone()
            if row is None:
                raise KeyError(thread_id)
            turns = [{**json.loads(turn['body']), 'id': turn['id'], 'status': turn['status'], 'created_at': turn['created_at'], 'trace_id': turn['trace_id']}
                     for turn in db.execute('SELECT id, status, body, created_at, trace_id FROM llm_turns WHERE thread_id=? ORDER BY created_at', (thread_id,)).fetchall()]
        return {**dict(row), 'turns': turns}

    def rename(self, thread_id: str, title: Any) -> Dict[str, Any]:
        clean = _title(title)
        if not clean:
            raise ValueError(f'titles are 1–{MAX_TITLE} characters')
        with self.store.connect() as db:
            done = db.execute('UPDATE llm_threads SET title=?, updated_at=? WHERE id=? AND owner_id=?', (clean, _now(), thread_id, owner()))
            if getattr(done, 'rowcount', 1) == 0:
                raise KeyError(thread_id)
        return {k: v for k, v in self.get(thread_id).items() if k != 'turns'}

    def delete(self, thread_id: str) -> Dict[str, Any]:
        self.get(thread_id)
        with self.store.connect() as db:
            db.execute('DELETE FROM llm_turns WHERE thread_id=? AND owner_id=?', (thread_id, owner()))
            db.execute('DELETE FROM llm_threads WHERE id=? AND owner_id=?', (thread_id, owner()))
            delete_checkpoints(db, self.store, [thread_id])
        return {'deleted': thread_id}

    def variant(self, thread_id: str, choose: Optional[Any] = None) -> str:
        """The thread's A/B variant, assigned on first use with ``choose(thread_id)`` and kept for every later turn."""
        with self.store.connect() as db:
            row = db.execute('SELECT variant FROM llm_threads WHERE id=? AND owner_id=?', (thread_id, owner())).fetchone()
            if row is None:
                raise KeyError(thread_id)
            if row[0]:
                return row[0]
            chosen = choose(thread_id) if choose else 'orchestrated'
            db.execute('UPDATE llm_threads SET variant=? WHERE id=? AND owner_id=?', (chosen, thread_id, owner()))
        return chosen

    def trace_id(self, turn_id: str) -> Optional[str]:
        with self.store.connect() as db:
            row = db.execute('SELECT trace_id FROM llm_turns WHERE id=? AND owner_id=?', (turn_id, owner())).fetchone()
        return row[0] if row else None

    def save_turn(self, thread_id: str, turn: Dict[str, Any], status: str) -> None:
        """Insert or update a turn; the thread takes its first question as the title."""
        body = json.dumps({key: value for key, value in turn.items() if key not in ('facts', 'trace_id')}, default=str)
        now = _now()
        with self.store.connect() as db:
            db.execute('INSERT INTO llm_turns (id, thread_id, owner_id, question, status, body, created_at, updated_at, trace_id) VALUES (?,?,?,?,?,?,?,?,?) '
                       'ON CONFLICT(id) DO UPDATE SET status=excluded.status, body=excluded.body, updated_at=excluded.updated_at, '
                       'trace_id=COALESCE(excluded.trace_id, llm_turns.trace_id)',
                       (turn['turn_id'], thread_id, owner(), turn.get('question') or '', status, body, now, now, turn.get('trace_id')))
            db.execute("UPDATE llm_threads SET updated_at=?, title=CASE WHEN title='New conversation' THEN ? ELSE title END WHERE id=? AND owner_id=?",
                       (now, _title(turn.get('question')) or 'New conversation', thread_id, owner()))


def _title(value: Any) -> str:
    text = ' '.join(str(value or '').split())
    return text if len(text) <= MAX_TITLE else text[:MAX_TITLE - 1].rsplit(' ', 1)[0] + '…'
