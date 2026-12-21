"""Run-scoped artifact store: data by handle, never by value.

Every dataset, feature matrix or result a run produces is written once under
``<root>/<run_id>/`` and described by an immutable ``ArtifactHandle`` (schema, shape,
summary statistics, checksum). Stages and agents pass handles; only ``summary`` and
``sample`` output may ever reach a model (see ``context.py``). Files are written in safe,
non-executable formats (parquet, .npy without pickles, JSON, raw bytes) and verified
against their checksum on every read.

The root is ``QUANTERM_AUTOQUANT_DIR`` or ``artifacts/autoquant`` (the
``autoquant-artifacts`` volume in Docker). ``prune`` removes runs older than N days.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
FRAME, ARRAY, JSON, BYTES = 'frame', 'array', 'json', 'bytes'
EXTENSIONS = {FRAME: '.parquet', ARRAY: '.npy', JSON: '.json', BYTES: '.bin'}
_NAME = re.compile(r'[a-z0-9][a-z0-9_.-]{0,63}')
_RUN = re.compile(r'[a-f0-9]{8,64}')
MAX_STAT_COLUMNS = 50
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024


def default_root() -> Path:
    return Path(os.environ.get('QUANTERM_AUTOQUANT_DIR') or ROOT / 'artifacts' / 'autoquant')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_safe(value: Any, digits: int = 6) -> Any:
    """Plain JSON values: numpy scalars unwrapped, non-finite floats as None, floats rounded, times as ISO strings."""
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return float(f'{number:.{digits}g}') if math.isfinite(number) else None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return None if pd.isna(value) else value.isoformat()
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, dict):
        return {str(key): json_safe(item, digits) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item, digits) for item in value]
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


@dataclass(frozen=True)
class ArtifactHandle:
    id: str
    run_id: str
    name: str
    kind: str
    file: str
    shape: Tuple[int, ...]
    schema: Dict[str, str]
    bytes: int
    checksum: str
    created_at: str
    stats: Dict[str, Any] = field(default_factory=dict)

    def summary(self) -> Dict[str, Any]:
        """The model-safe description of this artifact (no values beyond summary statistics)."""
        return {'artifact': self.id, 'kind': self.kind, 'shape': list(self.shape), 'schema': dict(self.schema), 'stats': self.stats}

    def to_dict(self) -> Dict[str, Any]:
        record = asdict(self)
        record['shape'] = list(self.shape)
        return record

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ArtifactHandle':
        return cls(**{**data, 'shape': tuple(data['shape'])})


def _column_stats(series: pd.Series) -> Dict[str, Any]:
    count = int(series.size)
    missing = int(series.isna().sum())
    out: Dict[str, Any] = {'count': count, 'missing_ratio': missing / count if count else None}
    if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
        values = series.astype(float).replace([np.inf, -np.inf], np.nan).dropna()
        if len(values):
            out.update(mean=values.mean(), std=values.std(ddof=1) if len(values) > 1 else None, min=values.min(), p50=values.median(), max=values.max())
    elif pd.api.types.is_datetime64_any_dtype(series):
        values = series.dropna()
        if len(values):
            out.update(min=values.min(), max=values.max())
    else:
        out['unique'] = int(series.nunique(dropna=True))
    return out


def _frame_stats(frame: pd.DataFrame) -> Dict[str, Any]:
    columns = list(frame.columns)[:MAX_STAT_COLUMNS]
    stats: Dict[str, Any] = {'columns': {str(column): _column_stats(frame[column]) for column in columns}}
    if len(frame.columns) > MAX_STAT_COLUMNS:
        stats['columns_truncated'] = len(frame.columns) - MAX_STAT_COLUMNS
    if isinstance(frame.index, pd.DatetimeIndex) and len(frame.index):
        stats['index'] = {'start': frame.index.min(), 'end': frame.index.max(), 'tz': str(frame.index.tz) if frame.index.tz else None}
    return json_safe(stats)


def _describe(kind: str, value: Any) -> Tuple[Tuple[int, ...], Dict[str, str], Dict[str, Any]]:
    if kind == FRAME:
        return tuple(int(n) for n in value.shape), {str(column): str(dtype) for column, dtype in value.dtypes.items()}, _frame_stats(value)
    if kind == ARRAY:
        stats = _column_stats(pd.Series(value.ravel())) if value.dtype.kind in 'biufM' else {}
        return tuple(int(n) for n in value.shape), {'dtype': str(value.dtype)}, json_safe(stats)
    if kind == JSON:
        if isinstance(value, dict):
            keys = list(value)[:MAX_STAT_COLUMNS]
            return (len(value),), {'type': 'object'}, json_safe({'keys': keys, 'keys_truncated': max(0, len(value) - len(keys))})
        if isinstance(value, list):
            return (len(value),), {'type': 'array'}, {}
        return (), {'type': type(value).__name__}, {}
    return (len(value),), {'type': 'bytes'}, {}


def _encode(kind: str, value: Any) -> bytes:
    buffer = io.BytesIO()
    if kind == FRAME:
        value.to_parquet(buffer)
        return buffer.getvalue()
    if kind == ARRAY:
        if value.dtype == object:
            raise ValueError('object arrays cannot be stored; convert to a numeric dtype or a frame')
        np.save(buffer, value, allow_pickle=False)
        return buffer.getvalue()
    if kind == JSON:
        return json.dumps(value, separators=(',', ':'), allow_nan=False).encode()
    return bytes(value)


def _decode(kind: str, data: bytes) -> Any:
    if kind == FRAME:
        return pd.read_parquet(io.BytesIO(data))
    if kind == ARRAY:
        return np.load(io.BytesIO(data), allow_pickle=False)
    if kind == JSON:
        return json.loads(data)
    return data


def kind_of(value: Any) -> str:
    if isinstance(value, pd.Series):
        return FRAME
    if isinstance(value, pd.DataFrame):
        return FRAME
    if isinstance(value, np.ndarray):
        return ARRAY
    if isinstance(value, (bytes, bytearray, memoryview)):
        return BYTES
    if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
        return JSON
    raise TypeError(f'cannot store {type(value).__name__} as an artifact')


def kind_from_filename(name: str) -> str:
    for kind, extension in EXTENSIONS.items():
        if name.endswith(extension):
            return kind
    return BYTES


class ArtifactStore:
    """Append-only artifacts for one run. Handles from other runs are refused."""

    def __init__(self, run_id: str, *, root: Optional[Path] = None) -> None:
        if not _RUN.fullmatch(run_id):
            raise ValueError('run_id must be a hex identifier')
        self.run_id = run_id
        self.root = Path(root) if root is not None else default_root()
        self.directory = self.root / run_id
        self._lock = threading.Lock()

    # Index ---------------------------------------------------------------------------------------
    def _index_path(self) -> Path:
        return self.directory / 'index.json'

    def _read_index(self) -> Dict[str, Dict[str, Any]]:
        try:
            return json.loads(self._index_path().read_text())
        except FileNotFoundError:
            return {}

    def _write_index(self, index: Dict[str, Dict[str, Any]]) -> None:
        temporary = self._index_path().with_suffix('.tmp')
        temporary.write_text(json.dumps(index, indent=1, sort_keys=True))
        temporary.replace(self._index_path())

    # Writing -------------------------------------------------------------------------------------
    def put(self, value: Any, name: str) -> ArtifactHandle:
        """Store ``value`` under ``name`` (lowercase letters, digits, ``_.-``); names are write-once."""
        kind = kind_of(value)
        if isinstance(value, pd.Series):
            value = value.to_frame(name=str(value.name) if value.name is not None else 'value')
        return self._store(kind, value, _encode(kind, value), name)

    def put_file(self, data: bytes, name: str, kind: Optional[str] = None) -> ArtifactHandle:
        """Register bytes produced elsewhere (e.g. pulled from a sandbox); the format is validated by decoding it."""
        kind = kind or kind_from_filename(name)
        try:
            value = _decode(kind, data)
        except Exception as exc:
            raise ValueError(f'{name} is not a valid {kind} file: {exc}') from exc
        return self._store(kind, value, bytes(data), name)

    def _store(self, kind: str, value: Any, data: bytes, name: str) -> ArtifactHandle:
        stem = name[:-len(EXTENSIONS[kind])] if name.endswith(EXTENSIONS[kind]) else name
        if not _NAME.fullmatch(stem):
            raise ValueError('artifact names use lowercase letters, digits, "_", "." and "-" (at most 64 characters)')
        if len(data) > MAX_ARTIFACT_BYTES:
            raise ValueError(f'artifact {stem} is larger than {MAX_ARTIFACT_BYTES // 1024 // 1024} MB')
        shape, schema, stats = _describe(kind, value)
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            index = self._read_index()
            if stem in index:
                raise ValueError(f'artifact {stem} already exists in this run; artifacts are write-once')
            file = stem + EXTENSIONS[kind]
            (self.directory / file).write_bytes(data)
            handle = ArtifactHandle(id=f'{self.run_id}:{stem}', run_id=self.run_id, name=stem, kind=kind, file=file, shape=shape, schema=schema,
                                    bytes=len(data), checksum=hashlib.sha256(data).hexdigest(), created_at=_now(), stats=stats)
            index[stem] = handle.to_dict()
            self._write_index(index)
        return handle

    # Reading -------------------------------------------------------------------------------------
    def get(self, ref: Any) -> ArtifactHandle:
        """A handle by name, id or handle; KeyError if absent, PermissionError if it belongs to another run."""
        if isinstance(ref, ArtifactHandle):
            run_id, name = ref.run_id, ref.name
        else:
            text = str(ref)
            run_id, name = text.split(':', 1) if ':' in text else (self.run_id, text)
        if run_id != self.run_id:
            raise PermissionError('artifact belongs to another run')
        found = self._read_index().get(name)
        if found is None:
            raise KeyError(f'no artifact named {name} in this run')
        return ArtifactHandle.from_dict(found)

    def list(self) -> List[ArtifactHandle]:
        return [ArtifactHandle.from_dict(item) for _, item in sorted(self._read_index().items(), key=lambda pair: pair[1]['created_at'])]

    def read_bytes(self, ref: Any) -> bytes:
        handle = self.get(ref)
        data = (self.directory / handle.file).read_bytes()
        if hashlib.sha256(data).hexdigest() != handle.checksum:
            raise ValueError(f'artifact {handle.name} failed its checksum; it was modified after it was written')
        return data

    def open(self, ref: Any) -> Any:
        """The stored value (code-side only: never pass the result to a model; use ``summary``/``sample``)."""
        handle = self.get(ref)
        return _decode(handle.kind, self.read_bytes(handle))

    def sample(self, ref: Any, n: int = 5) -> Any:
        """A small, deterministic, JSON-safe sample: ``n`` evenly spaced rows (frames/arrays) or leading items (JSON)."""
        handle = self.get(ref)
        if handle.kind == BYTES or n <= 0:
            return None
        value = self.open(handle)
        if handle.kind == FRAME:
            rows = len(value)
            positions = sorted({round(i * (rows - 1) / max(n - 1, 1)) for i in range(min(n, rows))}) if rows else []
            picked = value.iloc[positions]
            index = [json_safe(item) for item in picked.index]
            records = json_safe(picked.to_dict(orient='records'))
            return [{'_index': key, **record} for key, record in zip(index, records)]
        if handle.kind == ARRAY:
            if value.ndim == 0:
                return json_safe(value.item())
            flat = value.reshape(len(value), -1) if value.ndim > 1 else value
            rows = len(flat)
            positions = sorted({round(i * (rows - 1) / max(n - 1, 1)) for i in range(min(n, rows))}) if rows else []
            return json_safe(flat[positions].tolist())
        if isinstance(value, list):
            return json_safe(value[:n])
        if isinstance(value, dict):
            return json_safe({key: value[key] for key in list(value)[:n]})
        return json_safe(value)


def prune(*, root: Optional[Path] = None, keep_days: float = 30.0, now: Optional[float] = None) -> int:
    """Delete run directories untouched for ``keep_days``; returns how many were removed."""
    base = Path(root) if root is not None else default_root()
    if not base.is_dir():
        return 0
    cutoff = (now if now is not None else time.time()) - keep_days * 86400
    removed = 0
    for path in base.iterdir():
        if path.is_dir() and _RUN.fullmatch(path.name) and path.stat().st_mtime < cutoff:
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
    return removed
