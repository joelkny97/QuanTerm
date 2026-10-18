"""Small persistent cache for provider documents (JSON responses) with a maximum age.

Shares the history cache's SQLite file (``QUANTERM_HISTORY_CACHE``), in its own table.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from threading import Lock
from typing import Any, Optional

DEFAULT_PATH = Path(__file__).resolve().parents[2] / 'artifacts/history_cache.sqlite3'


class DocumentCache:
    def __init__(self, path: os.PathLike | str) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS documents (key TEXT PRIMARY KEY, fetched REAL, body TEXT)')

    def get(self, key: str, max_age: float) -> Optional[Any]:
        """The cached document if it is younger than ``max_age`` seconds (any age when ``max_age`` is infinite)."""
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            row = db.execute('SELECT fetched, body FROM documents WHERE key=?', (key,)).fetchone()
        if row is None or time.time() - row[0] > max_age:
            return None
        return json.loads(row[1])

    def put(self, key: str, value: Any) -> None:
        with self._lock, closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('INSERT OR REPLACE INTO documents VALUES (?, ?, ?)', (key, time.time(), json.dumps(value)))

    def clear(self, prefix: str = '') -> int:
        with self._lock, closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            return db.execute('DELETE FROM documents WHERE key LIKE ?', (prefix + '%',)).rowcount


def document_cache_from_env() -> Optional[DocumentCache]:
    location = os.environ.get('QUANTERM_HISTORY_CACHE', str(DEFAULT_PATH))
    return None if location.lower() in ('off', 'none', '0', '') else DocumentCache(location)
