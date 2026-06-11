from typing import Protocol, runtime_checkable
import csv
import json
from typing import (
    Any,
    AsyncIterator,
    Dict,
    Iterator,
    Optional,
)

# Optional parquet support: try to import fast options at runtime.
_HAS_PANDAS = False
_HAS_PYARROW = False
try:
    import pandas as _pd
    _HAS_PANDAS = True
except Exception:
    _pd = None

try:
    import pyarrow.parquet as _pq
    _HAS_PYARROW = True
except Exception:
    _pq = None

@runtime_checkable
class FileFormat(Protocol):
    """Strategy interface for file formats."""

    def needs_binary(self) -> bool:
        """Return True if the format expects a binary file object (e.g., parquet)."""
        ...

    def supports_async(self) -> bool:
        """Return True if this format provides an async iterator implementation."""
        ...

    def iter_sync(self, file_obj) -> Iterator[Dict[str, Any]]:
        """Synchronous iterator over parsed records."""
        ...

    def iter_async(self, file_obj) -> AsyncIterator[Dict[str, Any]]:
        """Asynchronous iterator over parsed records (optional)."""
        ...


class CsvFileFormat:
    def __init__(self, delimiter: str = ",", encoding: str = "utf-8") -> None:
        self.delimiter = delimiter
        self.encoding = encoding

    def needs_binary(self) -> bool:
        return False

    def supports_async(self) -> bool:
        return False

    def iter_sync(self, file_obj) -> Iterator[Dict[str, Any]]:
        reader = csv.DictReader(file_obj, delimiter=self.delimiter)
        for row in reader:
            yield dict(row)

    async def iter_async(self, file_obj) -> AsyncIterator[Dict[str, Any]]:
        # not implemented; file-based async handled by outer class using threadpool
        raise NotImplementedError


class JsonlFileFormat:
    def __init__(self, encoding: str = "utf-8") -> None:
        self.encoding = encoding

    def needs_binary(self) -> bool:
        return False

    def supports_async(self) -> bool:
        return False

    def iter_sync(self, file_obj) -> Iterator[Dict[str, Any]]:
        for line in file_obj:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)

    async def iter_async(self, file_obj) -> AsyncIterator[Dict[str, Any]]:
        raise NotImplementedError


class ParquetFileFormat:
    def needs_binary(self) -> bool:
        return True

    def supports_async(self) -> bool:
        return False

    def iter_sync(self, file_obj) -> Iterator[Dict[str, Any]]:
        # file_obj is a binary file: we will try to use pandas or pyarrow
        if _HAS_PANDAS:
            # pandas can accept path-like or file buffer; file_obj may be a file handle
            try:
                # try pandas first
                df = _pd.read_parquet(file_obj)
                for row in df.to_dict(orient="records"):
                    yield row
                return
            except Exception:
                # fall through to pyarrow
                pass

        if _HAS_PYARROW:
            try:
                table = _pq.read_table(file_obj)
                for row in table.to_pylist():
                    yield row
                return
            except Exception as e:
                raise RuntimeError("Failed to read parquet data: %s" % (e,))

        raise RuntimeError("Parquet support requires 'pandas' or 'pyarrow' installed")


def _get_format_by_name(name: str) -> Optional[FileFormat]:
    n = name.lower()
    if n in ("csv", "text/csv"):
        return CsvFileFormat()
    if n in ("jsonl", "json-lines", "json_lines", "ndjson", "json"):
        return JsonlFileFormat()
    if n in ("parquet", "pq"):
        return ParquetFileFormat()
    return None
