"""Model registry: self-describing joblib artifacts plus a searchable metadata table.

Each artifact stores the fitted estimator with everything needed to predict:
feature pipeline, feature columns, label spec, task and decision threshold.
Loading refuses artifacts whose hash or scikit-learn minor version changed.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

from quanterm.storage.research import _now, _pack, _unpack
from quanterm.auth.context import owner

_ID_CHARS = set('0123456789abcdef')


def model_dir() -> Path:
    path = Path(os.environ.get('QUANTERM_MODEL_DIR') or Path(__file__).resolve().parents[2] / 'artifacts' / 'models')
    path.mkdir(parents=True, exist_ok=True)
    return path


def _path(key: str) -> Path:
    if not isinstance(key, str) or len(key) != 32 or set(key) - _ID_CHARS:
        raise ValueError('model ID must be a 32-character hex string')
    return model_dir() / f'{key}.joblib'


def _sklearn_version() -> str:
    import sklearn
    return sklearn.__version__


def save_artifact(estimator: Any, meta: Dict[str, Any]) -> Dict[str, Any]:
    import joblib
    key = uuid4().hex
    path = _path(key)
    record = {**meta, 'id': key, 'created_at': _now(), 'sklearn_version': _sklearn_version()}
    joblib.dump({'estimator': estimator, 'meta': record}, path, compress=3)
    record['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    record['size_bytes'] = path.stat().st_size
    return record


def load_artifact(key: str, expected_sha: Optional[str] = None) -> Dict[str, Any]:
    import joblib
    path = _path(key)
    if not path.exists():
        raise ValueError('model artifact not found; it may have been deleted')
    if expected_sha and hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha:
        raise ValueError('model artifact changed on disk; retrain the model')
    bundle = joblib.load(path)
    saved, current = bundle['meta']['sklearn_version'], _sklearn_version()
    if saved.split('.')[:2] != current.split('.')[:2]:
        raise ValueError(f'model was trained with scikit-learn {saved}; this server runs {current}. Retrain the model.')
    return bundle


class ModelStore:
    def __init__(self, store) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS models (id TEXT PRIMARY KEY, name TEXT NOT NULL, symbol TEXT NOT NULL, task TEXT NOT NULL, created_at TEXT NOT NULL, body BLOB NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'models')

    def register(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self.store.connect() as db:
            db.execute('INSERT INTO models (id, name, symbol, task, created_at, body, owner_id) VALUES (?,?,?,?,?,?,?)', (record['id'], record['name'], record['symbol'], record['task'], record['created_at'], _pack(record), owner()))
        return record

    def list(self) -> list[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = [_unpack(row[0]) for row in db.execute('SELECT body FROM models WHERE owner_id=? ORDER BY created_at DESC LIMIT 200', (owner(),))]
        keys = ('id', 'name', 'symbol', 'task', 'created_at', 'model', 'label', 'summary')
        return [{key: row.get(key) for key in keys} for row in rows]

    def get(self, key: str) -> Dict[str, Any]:
        with self.store.connect() as db:
            row = db.execute('SELECT body FROM models WHERE id=? AND owner_id=?', (key, owner())).fetchone()
        if row is None:
            raise KeyError(key)
        return _unpack(row[0])

    def delete(self, key: str) -> Dict[str, Any]:
        self.get(key)
        with self.store.connect() as db:
            db.execute('DELETE FROM models WHERE id=? AND owner_id=?', (key, owner()))
        path = _path(key)
        if path.exists():
            path.unlink()
        return {'deleted': key}
