"""Data feed abstractions and simple concrete feeds.

Provides:
- DataFeed: base abstract class
- FileDataFeed: CSV / JSON-lines / Parquet file feed (sync + async)
- NetworkDataFeed: adapter over AsyncIterable[dict]
- DatabaseDataFeed: flexible DB-backed feed (snapshot or poll modes), plus sqlite helpers

Notes:
- Parquet support is optional and uses pandas or pyarrow at runtime.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from abc import ABC
from pathlib import Path
from typing import (
    Any,
    AsyncIterable,
    AsyncIterator,
    Callable,
    Dict,
    Iterable,
    Iterator,
    List,
    Optional,
    Sequence,
    Tuple,
    Union,
)
from .fileformat import FileFormat, CsvFileFormat, JsonlFileFormat, ParquetFileFormat, _get_format_by_name





class DataFeed(ABC):
    """Abstract DataFeed contract - minimal lifecycle and iteration protocol.

    Implementations may implement sync iteration (__iter__), async iteration (__aiter__),
    or both.
    """

    def open(self) -> None:
        """Open or initialize underlying resources. Optional to override."""
        return None

    def close(self) -> None:
        """Close or clean up resources. Optional to override."""
        return None

    def subscribe(self, symbol: str) -> None:
        """Optional: subscribe to a symbol/stream. Implementations may ignore."""
        return None

    def unsubscribe(self, symbol: str) -> None:
        """Optional: unsubscribe. Implementations may ignore."""
        return None

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        raise NotImplementedError("Synchronous iteration not implemented for this feed")

    def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        raise NotImplementedError("Async iteration not implemented for this feed")


class FileDataFeed(DataFeed):
    """File-based feed using FileFormat implementations.

    This feed delegates parsing/iteration to a FileFormat strategy. The `formats`
    parameter may be a single format name (e.g. "csv", "jsonl", "parquet"), a
    sequence of names (tried in order), or a `FileFormat` instance.

    The implementation attempts to pick a format based on the provided value or
    by inspecting the file extension if `formats` is None.
    """

    def __init__(
        self,
        path: Union[str, Path],
        formats: Optional[Union[str, Sequence[str], "FileFormat"]] = None,
        csv_delimiter: str = ",",
        encoding: str = "utf-8",
    ) -> None:
        self.path = Path(path)
        self.csv_delimiter = csv_delimiter
        self.encoding = encoding
        self._file = None

        # Determine FileFormat instance
        if isinstance(formats, FileFormat):
            self._format = formats
        else:
            # normalize to list of names if provided; allow None for auto-detect
            if formats is None:
                names = []
            elif isinstance(formats, str):
                names = [formats]
            else:
                names = list(formats)
            self._format = self._select_format(names)

    def _select_format(self, names: Sequence[str]) -> "FileFormat":
        # If explicit names provided, try them in order
        for n in names:
            fmt = _get_format_by_name(n)
            if fmt is not None:
                return fmt

        # Auto-detect by extension
        ext = self.path.suffix.lower().lstrip('.')
        if ext in ("csv",):
            return CsvFileFormat(delimiter=self.csv_delimiter, encoding=self.encoding)
        if ext in ("jsonl", "json", "ndjson"):
            return JsonlFileFormat(encoding=self.encoding)
        if ext in ("parquet", "pq"):
            return ParquetFileFormat()

        # Fallback prefer csv then json
        return CsvFileFormat(delimiter=self.csv_delimiter, encoding=self.encoding)

    def open(self) -> None:
        if self._file is None:
            self._file = self.path.open("rb") if self._format.needs_binary() else self.path.open("r", encoding=self.encoding)

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            finally:
                self._file = None

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        # delegate to format's sync iterator
        close_after = False
        if self._file is None:
            self.open()
            close_after = True
        try:
            assert self._file is not None
            for item in self._format.iter_sync(self._file):
                yield item
        finally:
            if close_after:
                self.close()

    async def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        # prefer format's async implementation if available
        loop = asyncio.get_running_loop()
        close_after = False
        if self._file is None:
            self.open()
            close_after = True
        try:
            assert self._file is not None
            if self._format.supports_async():
                async for item in self._format.iter_async(self._file):
                    yield item
            else:
                it = self._format.iter_sync(self._file)
                while True:
                    try:
                        item = await loop.run_in_executor(None, next, it)
                    except StopIteration:
                        break
                    yield item
        finally:
            if close_after:
                self.close()

    def _normalize_row(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return dict(row)
    
    



class NetworkDataFeed(DataFeed):
    """Adapter for async stream-based data sources.

    Accepts an AsyncIterable[Dict[str, Any]] and forwards events. Network transports
    (websocket connections, etc.) should be implemented elsewhere and passed in.
    """

    def __init__(self, source: AsyncIterable[Dict[str, Any]]) -> None:
        self._source = source
        self._running = False

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        raise RuntimeError("NetworkDataFeed is asynchronous; use `async for` to iterate")

    async def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        async for item in self._source:
            yield item

    def open(self) -> None:
        self._running = True

    def close(self) -> None:
        self._running = False


# Type aliases for DB fetchers:
SyncRow = Dict[str, Any]
SyncFetchCallable = Callable[[], Iterable[SyncRow]]
AsyncFetchIterator = AsyncIterable[SyncRow]
AsyncFetchCallable = Callable[[], AsyncFetchIterator]


class DatabaseDataFeed(DataFeed):
    """Flexible database-backed feed.

    Two primary usage patterns are supported:
    - Snapshot mode: run a query once and yield results (sync or async).
    - Poll mode: repeatedly run a fetch function to yield new rows (useful for tailing).

    To remain driver-agnostic, DatabaseDataFeed accepts either:
    - a sync fetch callable: Callable[[], Iterable[Dict[str, Any]]]
    - an async iterable / async fetch callable: AsyncIterable[Dict[str, Any]] or Callable[[], AsyncIterable[...]]
    """

    def __init__(
        self,
        sync_fetch: Optional[SyncFetchCallable] = None,
        async_fetch: Optional[Union[AsyncFetchIterator, AsyncFetchCallable]] = None,
        poll_interval: float = 1.0,
        mode: str = "snapshot",
    ) -> None:
        if sync_fetch is None and async_fetch is None:
            raise ValueError("one of sync_fetch or async_fetch must be provided")
        self.sync_fetch = sync_fetch
        self.async_fetch = async_fetch
        self.poll_interval = poll_interval
        if mode not in ("snapshot", "poll"):
            raise ValueError("mode must be 'snapshot' or 'poll'")
        self.mode = mode
        self._running = False

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        if self.sync_fetch is None:
            raise RuntimeError("No sync_fetch provided for synchronous iteration")
        if self.mode == "snapshot":
            for row in self.sync_fetch():
                yield dict(row)
        else:
            # poll mode: repeatedly call sync_fetch; caller's fetch should return only new rows
            try:
                self._running = True
                while self._running:
                    for row in self.sync_fetch():
                        yield dict(row)
                    time.sleep(self.poll_interval)
            finally:
                self._running = False

    async def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        # If an async_fetch callable/iterable is provided, prefer it.
        if self.async_fetch is not None:
            # If it's a callable, call it to get an AsyncIterable
            async_iterable: AsyncIterable[Dict[str, Any]]
            if callable(self.async_fetch):
                async_iterable = self.async_fetch()  # type: ignore[assignment]
            else:
                async_iterable = self.async_fetch  # type: ignore[assignment]

            if self.mode == "snapshot":
                async for row in async_iterable:
                    yield dict(row)
            else:
                # poll mode: async iterable should yield new rows and block/wait as needed; otherwise we loop
                try:
                    self._running = True
                    async for row in async_iterable:
                        yield dict(row)
                        if not self._running:
                            break
                finally:
                    self._running = False
            return

        # Fall back to sync_fetch executed in threadpool
        if self.sync_fetch is None:
            raise RuntimeError("No fetch function available for async iteration")

        loop = asyncio.get_running_loop()
        try:
            self._running = True
            while self._running:
                # run the sync fetch in executor
                rows = await loop.run_in_executor(None, lambda: list(self.sync_fetch()))
                for row in rows:
                    yield dict(row)
                if self.mode == "snapshot":
                    break
                await asyncio.sleep(self.poll_interval)
        finally:
            self._running = False

    def open(self) -> None:
        self._running = True

    def close(self) -> None:
        self._running = False

    # Convenience factory methods for sqlite3
    @classmethod
    def from_sqlite_snapshot(
        cls, db_path: Union[str, Path], query: str, params: Optional[Sequence[Any]] = None
    ) -> "DatabaseDataFeed":
        """Create a snapshot feed from an sqlite3 DB and query."""
        params = tuple(params or ())

        def sync_fetch() -> Iterable[Dict[str, Any]]:
            con = sqlite3.connect(str(db_path))
            con.row_factory = sqlite3.Row
            try:
                cur = con.execute(query, params)
                cols = cur.description and [c[0] for c in cur.description] or []
                for r in cur:
                    # sqlite3.Row maps like a mapping
                    yield {k: r[k] for k in cols}
            finally:
                con.close()

        return cls(sync_fetch=sync_fetch, mode="snapshot")

    @classmethod
    def from_sqlite_poll(
        cls,
        db_path: Union[str, Path],
        base_query: str,
        key_column: str,
        start_after: Optional[Any] = None,
        poll_interval: float = 1.0,
    ) -> "DatabaseDataFeed":
        """Create a polling sqlite feed.

        `base_query` must be a SELECT that selects key_column and other fields, e.g.:
            SELECT id, ts, price FROM market_ticks WHERE id > ? ORDER BY id ASC

        This factory uses a simple incremental key strategy (numeric or comparable) and
        substitutes the last-seen key into the query using a single ? placeholder.
        """
        last = start_after

        def sync_fetch() -> Iterable[Dict[str, Any]]:
            nonlocal last
            con = sqlite3.connect(str(db_path))
            con.row_factory = sqlite3.Row
            try:
                # execute with last (use -inf or None depending on your schema)
                params = (last,) if last is not None else (None,)
                cur = con.execute(base_query, params)
                cols = cur.description and [c[0] for c in cur.description] or []
                rows = list(cur)
                if not rows:
                    return []
                # yield rows and update last to last row's key
                for r in rows:
                    yield {k: r[k] for k in cols}
                # update last to the last returned row's key value
                last = rows[-1][key_column]
            finally:
                con.close()

        return cls(sync_fetch=sync_fetch, poll_interval=poll_interval, mode="poll")


__all__ = ["DataFeed", "FileDataFeed", "NetworkDataFeed", "DatabaseDataFeed"]
