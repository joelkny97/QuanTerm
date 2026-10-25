"""👍/👎 on assistant answers: kept per user, and sent to Langfuse as a ``user_rating`` score when tracing is on."""
from __future__ import annotations

from typing import Any, Dict, Optional
from uuid import uuid4

from quanterm.auth.context import owner
from quanterm.storage.research import _now


class Feedback:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS llm_feedback (id TEXT PRIMARY KEY, owner_id TEXT, turn_id TEXT NOT NULL, trace_id TEXT, value INTEGER NOT NULL, '
                       'comment TEXT, created_at TEXT NOT NULL)')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS llm_feedback_turn ON llm_feedback (owner_id, turn_id)')

    def record(self, turn_id: str, value: Any, *, trace_id: Optional[str] = None, comment: Any = None) -> Dict[str, Any]:
        if value not in (0, 1, True, False):
            raise ValueError('value must be 1 (helpful) or 0 (not helpful)')
        text = str(comment or '').strip()[:500] or None
        row = {'id': uuid4().hex, 'turn_id': turn_id, 'trace_id': trace_id, 'value': int(value), 'comment': text, 'created_at': _now()}
        with self.store.connect() as db:
            db.execute('INSERT INTO llm_feedback (id, owner_id, turn_id, trace_id, value, comment, created_at) VALUES (?,?,?,?,?,?,?) '
                       'ON CONFLICT(owner_id, turn_id) DO UPDATE SET value=excluded.value, comment=excluded.comment, created_at=excluded.created_at',
                       (row['id'], owner(), turn_id, trace_id, row['value'], text, row['created_at']))
        return row
