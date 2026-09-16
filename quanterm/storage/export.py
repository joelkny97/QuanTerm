"""Portable dataset exports shared by API clients."""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping, Sequence, Tuple


def export_rows(rows: Sequence[Mapping[str, Any]], format: str) -> Tuple[bytes, str]:
    keys = list(dict.fromkeys(key for row in rows for key in row))
    if format == 'json':
        return json.dumps(list(rows), allow_nan=False, indent=2).encode(), 'application/json'
    if format == 'jsonl':
        return ''.join(json.dumps(dict(row), allow_nan=False) + '\n' for row in rows).encode(), 'application/x-ndjson'
    if not rows:
        raise ValueError('no records to export in this format')
    if format == 'csv':
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue().encode(), 'text/csv'
    if format == 'parquet':
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise ValueError('Parquet export requires the Python data extra: pip install -e ".[data]"') from exc
        output = io.BytesIO()
        # A column appearing only on a later corporate-action row must survive.
        pq.write_table(pa.Table.from_pylist([{key: row.get(key) for key in keys} for row in rows]), output, compression='zstd')
        return output.getvalue(), 'application/octet-stream'
    if format == 'sqlite':
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'dataset.sqlite'
            db = sqlite3.connect(path)
            try:
                quoted = [f'"{key.replace(chr(34), chr(34) * 2)}"' for key in keys]
                db.execute(f'CREATE TABLE data ({",".join(quoted)})')
                values = [[json.dumps(row.get(key)) if isinstance(row.get(key), (dict, list)) else row.get(key) for key in keys] for row in rows]
                db.executemany(f'INSERT INTO data VALUES ({",".join("?" for _ in keys)})', values)
                db.commit()
            finally:
                db.close()
            return path.read_bytes(), 'application/vnd.sqlite3'
    raise ValueError('choose csv, json, jsonl, parquet, or sqlite')
