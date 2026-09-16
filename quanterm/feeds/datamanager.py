"""Research-oriented data manager for historical market data.

The module starts with a deliberately small, dependency-light foundation:
- feed registration and dispatch
- OHLCV normalization
- basic cleaning and quality flags
- point-in-time availability and universe checks

It is designed to sit above concrete feeds such as ``FileDataFeed`` and future
API/database feeds while keeping notebook usage straightforward.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Protocol, Sequence, Tuple, Union

from .datafeed import DataFeed, FileDataFeed


OHLCV_COLUMNS = ("symbol", "timestamp", "open", "high", "low", "close", "volume")
OPTIONAL_TIME_COLUMNS = ("event_time", "available_time")


@dataclass(frozen=True)
class DataRequest:
    """A normalized request for historical OHLCV data."""

    symbols: Tuple[str, ...]
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    timeframe: str = "1d"
    adjusted: bool = True
    source: Optional[str] = None
    as_of: Optional[datetime] = None

    @classmethod
    def create(
        cls,
        symbols: Union[str, Sequence[str]],
        start: Optional[Union[str, datetime]] = None,
        end: Optional[Union[str, datetime]] = None,
        timeframe: str = "1d",
        adjusted: bool = True,
        source: Optional[str] = None,
        as_of: Optional[Union[str, datetime]] = None,
    ) -> "DataRequest":
        normalized_symbols = _normalize_symbols(symbols)
        return cls(
            symbols=normalized_symbols,
            start=_parse_datetime(start),
            end=_parse_datetime(end),
            timeframe=timeframe,
            adjusted=adjusted,
            source=source,
            as_of=_parse_datetime(as_of),
        )


@dataclass(frozen=True)
class DataIssue:
    """A validation or cleaning issue found in a row or dataset."""

    code: str
    message: str
    symbol: Optional[str] = None
    timestamp: Optional[datetime] = None
    severity: str = "error"


@dataclass
class DataQualityReport:
    """Validation summary returned by the data manager."""

    row_count: int = 0
    issues: List[DataIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)

    def add(
        self,
        code: str,
        message: str,
        row: Optional[Mapping[str, Any]] = None,
        severity: str = "error",
    ) -> None:
        self.issues.append(
            DataIssue(
                code=code,
                message=message,
                symbol=str(row["symbol"]) if row and row.get("symbol") else None,
                timestamp=row.get("timestamp") if row else None,
                severity=severity,
            )
        )


@dataclass(frozen=True)
class MarketDataSet:
    """Canonical market data result.

    Rows are plain dictionaries so the first version works without pandas. The
    schema is stable enough to convert to pandas, Arrow, or C++ columnar blocks
    later.
    """

    rows: Tuple[Dict[str, Any], ...]
    request: DataRequest
    report: DataQualityReport

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        return iter(self.rows)

    def to_records(self) -> List[Dict[str, Any]]:
        return [dict(row) for row in self.rows]


class HistoricalDataFeed(Protocol):
    """Optional richer feed contract for historical OHLCV providers."""

    def fetch_ohlcv(self, request: DataRequest) -> Iterable[Mapping[str, Any]]:
        ...


class StaticUniverseProvider:
    """Simple point-in-time universe provider.

    Membership values may be either bare symbols or dictionaries containing
    ``symbol``, ``start``/``end`` availability dates.
    """

    def __init__(self, memberships: Mapping[str, Sequence[Union[str, Mapping[str, Any]]]]) -> None:
        self._memberships = memberships

    def symbols(self, universe_name: str, as_of: Optional[Union[str, datetime]] = None) -> Tuple[str, ...]:
        as_of_dt = _parse_datetime(as_of)
        members = self._memberships.get(universe_name, ())
        result: List[str] = []
        for member in members:
            if isinstance(member, str):
                result.append(member.upper())
                continue

            symbol = str(member["symbol"]).upper()
            start = _parse_datetime(member.get("start"))
            end = _parse_datetime(member.get("end"))
            if as_of_dt is None or _within_bounds(as_of_dt, start, end):
                result.append(symbol)
        return tuple(dict.fromkeys(result))


class DataManager:
    """Coordinates feeds, normalization, validation, and bias-aware filtering."""

    def __init__(
        self,
        feeds: Optional[Mapping[str, Union[DataFeed, HistoricalDataFeed]]] = None,
        default_source: Optional[str] = None,
        universe_provider: Optional[StaticUniverseProvider] = None,
        fail_on_validation: bool = False,
    ) -> None:
        self._feeds: Dict[str, Union[DataFeed, HistoricalDataFeed]] = dict(feeds or {})
        self.default_source = default_source or (next(iter(self._feeds), None))
        self.universe_provider = universe_provider
        self.fail_on_validation = fail_on_validation

    @classmethod
    def from_files(
        cls,
        files: Mapping[str, Union[str, Path]],
        default_source: Optional[str] = None,
        universe_provider: Optional[StaticUniverseProvider] = None,
    ) -> "DataManager":
        feeds = {name: FileDataFeed(path) for name, path in files.items()}
        return cls(feeds=feeds, default_source=default_source, universe_provider=universe_provider)

    def register_feed(self, name: str, feed: Union[DataFeed, HistoricalDataFeed], default: bool = False) -> None:
        self._feeds[name] = feed
        if default or self.default_source is None:
            self.default_source = name

    def list_sources(self) -> Tuple[str, ...]:
        return tuple(self._feeds)

    def load_csv(
        self,
        path: Union[str, Path],
        symbols: Union[str, Sequence[str]],
        start: Optional[Union[str, datetime]] = None,
        end: Optional[Union[str, datetime]] = None,
        as_of: Optional[Union[str, datetime]] = None,
    ) -> MarketDataSet:
        return self._load_file(path, "csv", symbols=symbols, start=start, end=end, as_of=as_of)

    def load_parquet(
        self,
        path: Union[str, Path],
        symbols: Union[str, Sequence[str]],
        start: Optional[Union[str, datetime]] = None,
        end: Optional[Union[str, datetime]] = None,
        as_of: Optional[Union[str, datetime]] = None,
    ) -> MarketDataSet:
        return self._load_file(path, "parquet", symbols=symbols, start=start, end=end, as_of=as_of)

    def get_universe(self, universe_name: str, as_of: Optional[Union[str, datetime]] = None) -> Tuple[str, ...]:
        if self.universe_provider is None:
            raise ValueError("No universe provider configured")
        return self.universe_provider.symbols(universe_name, as_of=as_of)

    def get_ohlcv(
        self,
        symbols: Optional[Union[str, Sequence[str]]] = None,
        start: Optional[Union[str, datetime]] = None,
        end: Optional[Union[str, datetime]] = None,
        timeframe: str = "1d",
        adjusted: bool = True,
        source: Optional[str] = None,
        as_of: Optional[Union[str, datetime]] = None,
        universe: Optional[str] = None,
    ) -> MarketDataSet:
        if universe is not None:
            symbols = self.get_universe(universe, as_of=as_of)
        if symbols is None:
            raise ValueError("symbols or universe is required")

        request = DataRequest.create(
            symbols=symbols,
            start=start,
            end=end,
            timeframe=timeframe,
            adjusted=adjusted,
            source=source or self.default_source,
            as_of=as_of,
        )
        feed = self._resolve_feed(request.source)
        raw_rows = self._fetch_rows(feed, request)
        rows, report = self._prepare_rows(raw_rows, request)
        if self.fail_on_validation and not report.passed:
            messages = "; ".join(issue.message for issue in report.issues)
            raise ValueError(f"Data validation failed: {messages}")
        return MarketDataSet(rows=tuple(rows), request=request, report=report)

    def validate(self, rows: Union[MarketDataSet, Iterable[Mapping[str, Any]]]) -> DataQualityReport:
        if isinstance(rows, MarketDataSet):
            return rows.report
        normalized = [self._normalize_row(row) for row in rows]
        report = DataQualityReport(row_count=len(normalized))
        for row in normalized:
            self._clean_row(row, report)
        self._validate_rows(normalized, report)
        return report

    def _resolve_feed(self, source: Optional[str]) -> Union[DataFeed, HistoricalDataFeed]:
        if source is None:
            raise ValueError("No data source configured")
        try:
            return self._feeds[source]
        except KeyError as exc:
            available = ", ".join(self._feeds) or "<none>"
            raise KeyError(f"Unknown data source '{source}'. Available sources: {available}") from exc

    def _fetch_rows(
        self,
        feed: Union[DataFeed, HistoricalDataFeed],
        request: DataRequest,
    ) -> Iterable[Mapping[str, Any]]:
        fetch = getattr(feed, "fetch_ohlcv", None)
        if callable(fetch):
            return fetch(request)
        return iter(feed)  # type: ignore[arg-type]

    def _load_file(
        self,
        path: Union[str, Path],
        file_format: str,
        symbols: Union[str, Sequence[str]],
        start: Optional[Union[str, datetime]] = None,
        end: Optional[Union[str, datetime]] = None,
        as_of: Optional[Union[str, datetime]] = None,
    ) -> MarketDataSet:
        request = DataRequest.create(
            symbols=symbols,
            start=start,
            end=end,
            source=file_format,
            as_of=as_of,
        )
        rows, report = self._prepare_rows(FileDataFeed(path, formats=file_format), request)
        if self.fail_on_validation and not report.passed:
            messages = "; ".join(issue.message for issue in report.issues)
            raise ValueError(f"Data validation failed: {messages}")
        return MarketDataSet(rows=tuple(rows), request=request, report=report)

    def _prepare_rows(
        self,
        raw_rows: Iterable[Mapping[str, Any]],
        request: DataRequest,
    ) -> Tuple[List[Dict[str, Any]], DataQualityReport]:
        report = DataQualityReport()
        rows: List[Dict[str, Any]] = []
        seen: set[Tuple[str, datetime]] = set()
        filtered_count = 0
        first_filtered: Optional[Dict[str, Any]] = None

        for raw in raw_rows:
            try:
                row = self._normalize_row(raw)
            except (KeyError, TypeError, ValueError) as exc:
                report.add("schema", f"Could not normalize row: {exc}", severity="error")
                continue

            if not self._matches_request(row, request):
                filtered_count += 1
                if first_filtered is None:
                    first_filtered = row
                continue

            key = (row["symbol"], row["timestamp"])
            if key in seen:
                row["quality_flags"].append("duplicate")
                report.add("duplicate", "Duplicate symbol/timestamp row", row, severity="warning")
            seen.add(key)

            self._clean_row(row, report)
            rows.append(row)

        rows.sort(key=lambda item: (item["symbol"], item["timestamp"]))
        report.row_count = len(rows)
        if not rows and filtered_count:
            report.add(
                "filtered_out",
                f"All {filtered_count} normalized row(s) were filtered out by the request symbols/date/as_of constraints",
                first_filtered,
                severity="warning",
            )
        self._validate_rows(rows, report)
        return rows, report

    def _normalize_row(self, raw: Mapping[str, Any]) -> Dict[str, Any]:
        row = {str(key).lower(): value for key, value in raw.items()}
        normalized = {
            "symbol": str(row["symbol"]).upper(),
            "timestamp": _parse_datetime(row.get("timestamp") or row.get("date") or row.get("datetime")),
            "open": _parse_float(row["open"]),
            "high": _parse_float(row["high"]),
            "low": _parse_float(row["low"]),
            "close": _parse_float(row["close"]),
            "volume": _parse_float(row["volume"]),
            "quality_flags": [],
        }
        for column in OPTIONAL_TIME_COLUMNS:
            normalized[column] = _parse_datetime(row.get(column)) if row.get(column) else normalized["timestamp"]
        if "adjusted_close" in row:
            normalized["adjusted_close"] = _parse_float(row["adjusted_close"])
        if "asset_id" in row:
            normalized["asset_id"] = str(row["asset_id"])
        # Preserve action/timing metadata so downstream execution cannot silently
        # discard a known split or dividend when assessing supported inputs.
        for column in ("dividend", "dividends", "split", "split_ratio", "stock_splits", "open_time", "close_time", "session_date"):
            if column in row:
                normalized[column] = row[column]
        return normalized

    def _matches_request(self, row: Mapping[str, Any], request: DataRequest) -> bool:
        timestamp = row["timestamp"]
        available_time = row.get("available_time", timestamp)
        if row["symbol"] not in request.symbols:
            return False
        if request.start and timestamp < request.start:
            return False
        if request.end and timestamp > request.end:
            return False
        if request.as_of and available_time > request.as_of:
            return False
        return True

    def _clean_row(self, row: Dict[str, Any], report: DataQualityReport) -> None:
        for column in ("open", "high", "low", "close", "volume"):
            if row[column] is None:
                row["quality_flags"].append(f"missing_{column}")
                report.add("missing", f"Missing {column}", row)

        prices = [row["open"], row["high"], row["low"], row["close"]]
        if any(value is not None and value < 0 for value in prices):
            row["quality_flags"].append("negative_price")
            report.add("negative_price", "Price fields must be non-negative", row)

        if row["volume"] is not None and row["volume"] < 0:
            row["quality_flags"].append("negative_volume")
            report.add("negative_volume", "Volume must be non-negative", row)

        if None not in (row["high"], row["low"]) and row["high"] < row["low"]:
            row["quality_flags"].append("high_below_low")
            report.add("price_range", "High is below low", row)

        if None not in prices:
            if row["open"] > row["high"] or row["close"] > row["high"]:
                row["quality_flags"].append("price_above_high")
                report.add("price_range", "Open/close is above high", row)
            if row["open"] < row["low"] or row["close"] < row["low"]:
                row["quality_flags"].append("price_below_low")
                report.add("price_range", "Open/close is below low", row)

        if row["available_time"] < row["event_time"]:
            row["quality_flags"].append("availability_before_event")
            report.add("lookahead_metadata", "available_time cannot be before event_time", row)

    def _validate_rows(self, rows: Sequence[Mapping[str, Any]], report: DataQualityReport) -> None:
        last_timestamp_by_symbol: Dict[str, datetime] = {}
        for row in rows:
            symbol = row["symbol"]
            timestamp = row["timestamp"]
            previous = last_timestamp_by_symbol.get(symbol)
            if previous and timestamp < previous:
                report.add("ordering", "Rows are not ordered by symbol/timestamp", row, severity="warning")
            last_timestamp_by_symbol[symbol] = timestamp


def _normalize_symbols(symbols: Union[str, Sequence[str]]) -> Tuple[str, ...]:
    if isinstance(symbols, str):
        symbols = (symbols,)
    normalized = tuple(dict.fromkeys(str(symbol).upper() for symbol in symbols if str(symbol).strip()))
    if not normalized:
        raise ValueError("at least one symbol is required")
    return normalized


def _parse_datetime(value: Optional[Union[str, datetime]]) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    return float(value)


def _within_bounds(value: datetime, start: Optional[datetime], end: Optional[datetime]) -> bool:
    if start and value < start:
        return False
    if end and value > end:
        return False
    return True


__all__ = [
    "DataIssue",
    "DataManager",
    "DataQualityReport",
    "DataRequest",
    "MarketDataSet",
    "StaticUniverseProvider",
]
