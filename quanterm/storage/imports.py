"""Bounded imports of CLI-compatible local research datasets."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict


def import_rows(content: bytes, suffix: str, *, table: str = 'data') -> list[Dict[str, Any]]:
    if len(content) > 900_000:
        raise ValueError('use a file smaller than 900 KB')
    suffix = suffix.lower()
    if suffix == '.csv':
        rows = list(csv.DictReader(io.StringIO(content.decode('utf-8-sig'))))
    elif suffix == '.json':
        document = json.loads(content)
        rows = document if isinstance(document, list) else document.get('rows', document.get('inputs')) if isinstance(document, dict) else None
    elif suffix in ('.jsonl', '.ndjson'):
        rows = [json.loads(line) for line in content.decode('utf-8-sig').splitlines() if line.strip()]
    elif suffix in ('.parquet', '.pq'):
        try:
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise ValueError('Parquet import requires the Python data extra') from exc
        parquet = pq.ParquetFile(io.BytesIO(content))
        if parquet.metadata.num_rows > 2000:
            raise ValueError('provide at most 2,000 rows')
        rows = parquet.read().to_pylist()
    elif suffix in ('.sqlite', '.sqlite3', '.db'):
        if not isinstance(table, str) or not 1 <= len(table) <= 80:
            raise ValueError('provide a SQLite table name')
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'input.sqlite'
            path.write_bytes(content)
            db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
            db.row_factory = sqlite3.Row
            try:
                quoted = table.replace('"', '""')
                rows = [dict(row) for row in db.execute(f'SELECT * FROM "{quoted}" LIMIT 2001')]
            except sqlite3.DatabaseError as exc:
                raise ValueError('unable to read the requested SQLite table') from exc
            finally:
                db.close()
    else:
        raise ValueError('choose CSV, JSON, JSONL, Parquet, or SQLite')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2000 or not all(isinstance(row, dict) for row in rows):
        raise ValueError('provide 1–2000 row objects')
    normalized = []
    for row in rows:
        record = {str(key).lower(): value.isoformat() if isinstance(value, (datetime, date)) else value for key, value in row.items()}
        for key in ('open', 'high', 'low', 'close', 'volume', 'adjusted_close', 'dividend', 'split_ratio'):
            if key in record and record[key] not in ('', None):
                record[key] = float(record[key])
        normalized.append(record)
    return normalized
