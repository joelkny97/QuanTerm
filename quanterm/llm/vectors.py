"""A small brute-force vector index stored in the research database (SQLite or Postgres).

Embeddings are kept as float32 BLOBs in one table; search normalizes and computes cosine
similarity in NumPy. This needs no extension (sqlite-vec cannot load in the system Python,
and pgvector would force Postgres locally), and at this corpus size — tens of thousands of
chunks — a full scan is sub-10ms. Rows are tagged with the embedding model, so switching
models simply ignores the old vectors instead of mixing dimensions.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

import numpy as np

from quanterm.storage.research import _pack, _unpack


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class VectorIndex:
    def __init__(self, store: Any, *, model: str, dim: int) -> None:
        self.store = store
        self.model = model
        self.dim = dim
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS llm_embeddings ('
                       'id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref TEXT, model TEXT NOT NULL, dim INTEGER NOT NULL, '
                       'text TEXT NOT NULL, vec BLOB NOT NULL, meta BLOB, created_at TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS llm_embeddings_model ON llm_embeddings (model, kind)')

    def upsert(self, items: Iterable[Dict[str, Any]]) -> int:
        """Store items shaped {id, kind, ref, text, vec: list[float], meta: dict}; returns rows written."""
        written = 0
        now = _now()
        with self.store.connect() as db:
            for item in items:
                vector = np.asarray(item['vec'], dtype=np.float32)
                if vector.size != self.dim:
                    raise ValueError(f'embedding has dim {vector.size}, expected {self.dim} for model {self.model}')
                db.execute(
                    'INSERT INTO llm_embeddings VALUES (?,?,?,?,?,?,?,?,?) '
                    'ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, ref=excluded.ref, model=excluded.model, dim=excluded.dim, '
                    'text=excluded.text, vec=excluded.vec, meta=excluded.meta, created_at=excluded.created_at',
                    (item['id'], item['kind'], item.get('ref'), self.model, self.dim, item['text'],
                     vector.tobytes(), _pack(item.get('meta') or {}), now))
                written += 1
        return written

    def count(self, *, all_models: bool = False) -> int:
        with self.store.connect() as db:
            if all_models:
                return int(db.execute('SELECT COUNT(*) FROM llm_embeddings').fetchone()[0])
            return int(db.execute('SELECT COUNT(*) FROM llm_embeddings WHERE model=?', (self.model,)).fetchone()[0])

    def ids(self, kind: str) -> List[str]:
        """Ids stored for this model under one kind (no vectors are read)."""
        with self.store.connect() as db:
            return [row[0] for row in db.execute('SELECT id FROM llm_embeddings WHERE model=? AND kind=?', (self.model, kind)).fetchall()]

    def delete(self, ids: Iterable[str]) -> int:
        """Remove rows by id for this model; returns rows removed."""
        removed = 0
        with self.store.connect() as db:
            for key in ids:
                cursor = db.execute('DELETE FROM llm_embeddings WHERE id=? AND model=?', (key, self.model))
                removed += max(0, cursor.rowcount or 0)
        return removed

    def _load(self, kind: Optional[str]) -> List[Dict[str, Any]]:
        query = 'SELECT id, kind, ref, text, vec, meta FROM llm_embeddings WHERE model=? AND dim=?'
        params: List[Any] = [self.model, self.dim]
        if kind:
            query += ' AND kind=?'
            params.append(kind)
        with self.store.connect() as db:
            return [dict(id=row[0], kind=row[1], ref=row[2], text=row[3], vec=row[4], meta=row[5])
                    for row in db.execute(query, tuple(params)).fetchall()]

    def search(self, query_vec: Iterable[float], *, k: int = 6, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self._load(kind)
        if not rows:
            return []
        matrix = np.vstack([np.frombuffer(bytes(row['vec']), dtype=np.float32) for row in rows])
        query = np.asarray(list(query_vec), dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(query) or 1.0)
        # NumPy 2.0 on macOS (Accelerate BLAS) raises spurious divide/overflow/invalid flags from matmul even on clean
        # unit vectors; the products are correct. Silence them, and zero any truly non-finite score so it never ranks.
        with np.errstate(divide='ignore', over='ignore', invalid='ignore'):
            scores = np.where(norms > 0, matrix @ query / np.where(norms > 0, norms, 1.0), 0.0)
        scores = np.nan_to_num(scores, nan=0.0, posinf=0.0, neginf=0.0)
        top = np.argsort(-scores)[:k]
        out = []
        for i in top:
            row = rows[int(i)]
            out.append({'id': row['id'], 'kind': row['kind'], 'ref': row['ref'], 'text': row['text'],
                        'score': round(float(scores[int(i)]), 4), 'meta': _unpack(bytes(row['meta'])) if row['meta'] else {}})
        return out
