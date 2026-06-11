"""Feed conversion and materialization extensions.

Converters transform rows while writers persist transformed rows into another
feed source. This lets an API feed become a file feed, a database feed, or any
future feed target registered as a writer strategy.
"""
from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Mapping, Optional, Protocol, Sequence, Union

from .datafeed import DataFeed, DatabaseDataFeed, FileDataFeed


class RowConverter(Protocol):
    def convert(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        ...


class FeedWriter(Protocol):
    formats: Sequence[str]

    def write(
        self,
        rows: Sequence[Mapping[str, Any]],
        target: Union[str, Path],
        options: Mapping[str, Any],
    ) -> DataFeed:
        ...


class FieldMapConverter:
    """Map provider-specific row fields into canonical field names."""

    def __init__(
        self,
        fields: Mapping[str, str],
        defaults: Optional[Mapping[str, Any]] = None,
        uppercase_symbol: bool = True,
    ) -> None:
        self.fields = dict(fields)
        self.defaults = dict(defaults or {})
        self.uppercase_symbol = uppercase_symbol

    def convert(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        converted = dict(self.defaults)
        for target, source in self.fields.items():
            converted[target] = _get_path(row, source)
        if self.uppercase_symbol and converted.get("symbol") is not None:
            converted["symbol"] = str(converted["symbol"]).upper()
        return converted


class ConverterPipeline:
    """Apply multiple row converters in order."""

    def __init__(self, converters: Sequence[RowConverter]) -> None:
        self.converters = tuple(converters)

    def convert(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        current = dict(row)
        for converter in self.converters:
            current = converter.convert(current)
        return current


class YahooQuoteToOhlcvConverter:
    """Convert Yahoo quote endpoint rows into the canonical OHLCV shape."""

    def convert(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        timestamp = row.get("regularMarketTime") or row.get("postMarketTime") or row.get("preMarketTime")
        price = row.get("regularMarketPrice")
        return {
            "symbol": str(row["symbol"]).upper(),
            "timestamp": _epoch_to_iso(timestamp),
            "open": row.get("regularMarketOpen", price),
            "high": row.get("regularMarketDayHigh", price),
            "low": row.get("regularMarketDayLow", price),
            "close": price,
            "volume": row.get("regularMarketVolume", 0),
            "available_time": _epoch_to_iso(timestamp),
        }


class ConvertedDataFeed(DataFeed):
    """DataFeed adapter that converts each row yielded by another feed."""

    def __init__(self, feed: DataFeed, converter: RowConverter) -> None:
        self.feed = feed
        self.converter = converter

    def open(self) -> None:
        self.feed.open()

    def close(self) -> None:
        self.feed.close()

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        for row in self.feed:
            yield self.converter.convert(row)


class CsvFeedWriter:
    formats = ("csv",)

    def write(
        self,
        rows: Sequence[Mapping[str, Any]],
        target: Union[str, Path],
        options: Mapping[str, Any],
    ) -> FileDataFeed:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = _fieldnames(rows)
        with path.open("w", newline="", encoding=str(options.get("encoding", "utf-8"))) as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return FileDataFeed(path, formats="csv")


class JsonlFeedWriter:
    formats = ("jsonl", "ndjson", "json")

    def write(
        self,
        rows: Sequence[Mapping[str, Any]],
        target: Union[str, Path],
        options: Mapping[str, Any],
    ) -> FileDataFeed:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding=str(options.get("encoding", "utf-8"))) as handle:
            for row in rows:
                handle.write(json.dumps(dict(row), default=str))
                handle.write("\n")
        return FileDataFeed(path, formats="jsonl")


class ParquetFeedWriter:
    formats = ("parquet", "pq")

    def write(
        self,
        rows: Sequence[Mapping[str, Any]],
        target: Union[str, Path],
        options: Mapping[str, Any],
    ) -> FileDataFeed:
        try:
            import pyarrow as pa  # type: ignore
            import pyarrow.parquet as pq  # type: ignore
        except Exception as exc:
            raise RuntimeError("Parquet materialization requires pyarrow") from exc

        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist([dict(row) for row in rows])
        pq.write_table(table, path)
        return FileDataFeed(path, formats="parquet")


class SqliteFeedWriter:
    formats = ("sqlite", "sqlite3", "database", "db")

    def write(
        self,
        rows: Sequence[Mapping[str, Any]],
        target: Union[str, Path],
        options: Mapping[str, Any],
    ) -> DatabaseDataFeed:
        path = Path(target)
        table = _quote_identifier(str(options.get("table", "market_data")))
        if not rows:
            raise ValueError("Cannot materialize an empty feed into SQLite without a schema")

        path.parent.mkdir(parents=True, exist_ok=True)
        columns = list(_fieldnames(rows))
        column_defs = ", ".join(
            f"{_quote_identifier(column)} {_sqlite_type(_first_non_null(rows, column))}"
            for column in columns
        )
        placeholders = ", ".join("?" for _ in columns)
        quoted_columns = ", ".join(_quote_identifier(column) for column in columns)

        with sqlite3.connect(path) as connection:
            if bool(options.get("replace", True)):
                connection.execute(f"DROP TABLE IF EXISTS {table}")
            connection.execute(f"CREATE TABLE IF NOT EXISTS {table} ({column_defs})")
            connection.executemany(
                f"INSERT INTO {table} ({quoted_columns}) VALUES ({placeholders})",
                [[_sqlite_value(row.get(column)) for column in columns] for row in rows],
            )

        query = str(options.get("query", f"SELECT * FROM {table}"))
        return DatabaseDataFeed.from_sqlite_snapshot(path, query)


class FeedWriterRegistry:
    """Registry for materialization writer strategies."""

    def __init__(self, writers: Optional[Sequence[FeedWriter]] = None) -> None:
        self._writers: Dict[str, FeedWriter] = {}
        for writer in writers or [CsvFeedWriter(), JsonlFeedWriter(), ParquetFeedWriter(), SqliteFeedWriter()]:
            self.register(writer)

    def register(self, writer: FeedWriter) -> None:
        for output_format in writer.formats:
            self._writers[output_format] = writer

    def get(self, output_format: str) -> FeedWriter:
        key = output_format.lower()
        try:
            return self._writers[key]
        except KeyError as exc:
            supported = ", ".join(sorted(self._writers))
            raise ValueError(f"Unsupported materialization format '{output_format}'. Supported: {supported}") from exc


class FeedMaterializer:
    """Persist one feed through a writer strategy and return the resulting feed."""

    def __init__(
        self,
        feed: DataFeed,
        converter: Optional[RowConverter] = None,
        writers: Optional[FeedWriterRegistry] = None,
    ) -> None:
        self.feed = ConvertedDataFeed(feed, converter) if converter is not None else feed
        self.writers = writers or FeedWriterRegistry()

    def write(
        self,
        target: Union[str, Path],
        output_format: Optional[str] = None,
        limit: Optional[int] = None,
        **options: Any,
    ) -> DataFeed:
        fmt = (output_format or Path(target).suffix.lstrip(".") or "csv").lower()
        rows = list(_take(self.feed, limit))
        return self.writers.get(fmt).write(rows, target, options)

    def to_file(
        self,
        path: Union[str, Path],
        file_format: Optional[str] = None,
        limit: Optional[int] = None,
        **options: Any,
    ) -> FileDataFeed:
        feed = self.write(path, output_format=file_format, limit=limit, **options)
        if not isinstance(feed, FileDataFeed):
            raise TypeError(f"Writer returned {type(feed).__name__}, expected FileDataFeed")
        return feed

    def to_database(
        self,
        path: Union[str, Path],
        table: str = "market_data",
        output_format: str = "sqlite",
        limit: Optional[int] = None,
        **options: Any,
    ) -> DatabaseDataFeed:
        feed = self.write(path, output_format=output_format, limit=limit, table=table, **options)
        if not isinstance(feed, DatabaseDataFeed):
            raise TypeError(f"Writer returned {type(feed).__name__}, expected DatabaseDataFeed")
        return feed


def build_converter(config: Optional[Mapping[str, Any]]) -> Optional[RowConverter]:
    if not config:
        return None

    converter_type = str(config.get("type", "field_map"))
    if converter_type == "field_map":
        return FieldMapConverter(
            fields=config.get("fields", {}),
            defaults=config.get("defaults", {}),
            uppercase_symbol=bool(config.get("uppercase_symbol", True)),
        )
    if converter_type == "pipeline":
        converters = [build_converter(item) for item in config.get("steps", []) if item]
        return ConverterPipeline([converter for converter in converters if converter is not None])
    if converter_type == "yahoo_quote_ohlcv":
        return YahooQuoteToOhlcvConverter()
    raise ValueError(f"Unsupported converter type: {converter_type}")


def _get_path(row: Mapping[str, Any], path: str) -> Any:
    current: Any = row
    for part in path.split("."):
        if isinstance(current, Mapping):
            current = current[part]
        else:
            raise KeyError(path)
    return current


def _take(feed: Iterable[Mapping[str, Any]], limit: Optional[int]) -> Iterator[Dict[str, Any]]:
    for index, row in enumerate(feed):
        if limit is not None and index >= limit:
            break
        yield dict(row)


def _fieldnames(rows: Sequence[Mapping[str, Any]]) -> Sequence[str]:
    ordered = []
    for row in rows:
        for key in row:
            if key not in ordered:
                ordered.append(key)
    return ordered


def _first_non_null(rows: Sequence[Mapping[str, Any]], column: str) -> Any:
    for row in rows:
        value = row.get(column)
        if value is not None:
            return value
    return None


def _sqlite_type(value: Any) -> str:
    if isinstance(value, bool):
        return "INTEGER"
    if isinstance(value, int):
        return "INTEGER"
    if isinstance(value, float):
        return "REAL"
    return "TEXT"


def _sqlite_value(value: Any) -> Any:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, default=str)
    return value


def _epoch_to_iso(value: Any) -> str:
    if value is None:
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(microsecond=0).isoformat()


def _quote_identifier(identifier: str) -> str:
    if not identifier.replace("_", "").isalnum():
        raise ValueError(f"Invalid SQLite identifier: {identifier}")
    return f'"{identifier}"'


__all__ = [
    "ConvertedDataFeed",
    "ConverterPipeline",
    "CsvFeedWriter",
    "FeedMaterializer",
    "FeedWriter",
    "FeedWriterRegistry",
    "FieldMapConverter",
    "JsonlFeedWriter",
    "ParquetFeedWriter",
    "RowConverter",
    "SqliteFeedWriter",
    "YahooQuoteToOhlcvConverter",
    "build_converter",
]
