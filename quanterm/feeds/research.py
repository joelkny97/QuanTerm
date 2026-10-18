"""Explicit daily-session adapter over existing mapping-based feeds."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime, time, timezone
from math import isclose, isfinite
from typing import Any, Iterable, Iterator, Mapping, Optional
from zoneinfo import ZoneInfo

from quanterm.core.market import Bar, MarketDataError


class BarFeed(ABC):
    @abstractmethod
    def __iter__(self) -> Iterator[Bar]:
        raise NotImplementedError


def _datetime(value: Any) -> datetime:
    result = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    # DataManager's legacy normalization uses naive UTC.
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


class DailyBarFeed(BarFeed):
    """Interpret row dates as session labels with explicit assumed session hours.

    This adapter does not supply an exchange holiday/early-close calendar.
    Explicit open_time/close_time override defaults. One symbol is required.
    Unadjusted rows that carry corporate actions are rejected: prepare them with
    ``quanterm.feeds.adjustments.adjust``. Rows marked ``adjustment='split'`` or
    ``'total_return'`` already reflect their actions in price; ``'raw'`` rows with
    actions are accepted only with ``accept_actions=True``, which the engine sets
    when it accounts for splits and dividends itself.
    """

    def __init__(
        self, rows: Iterable[Mapping[str, Any]], *, symbol: str,
        exchange_timezone: str = "America/New_York",
        session_open: time = time(9, 30), session_close: time = time(16),
        accept_actions: bool = False,
    ) -> None:
        self.rows = rows
        self.symbol = symbol.strip().upper()
        if not self.symbol:
            raise MarketDataError("symbol is required")
        self.zone = ZoneInfo(exchange_timezone)
        self.session_open = session_open
        self.session_close = session_close
        self.accept_actions = accept_actions

    def __iter__(self) -> Iterator[Bar]:
        previous: Optional[Bar] = None
        previous_factor: Optional[float] = None
        for raw in self.rows:
            row = {str(key).lower(): value for key, value in raw.items()}
            if str(row.get("symbol", self.symbol)).strip().upper() != self.symbol:
                continue
            try:
                stamp = row.get("session_date") or row.get("timestamp") or row.get("date") or row.get("close_time")
                session = stamp if isinstance(stamp, date) and not isinstance(stamp, datetime) else _datetime(stamp).date()
                opened = _datetime(row["open_time"]) if row.get("open_time") else datetime.combine(session, self.session_open, self.zone).astimezone(timezone.utc)
                closed = _datetime(row["close_time"]) if row.get("close_time") else datetime.combine(session, self.session_close, self.zone).astimezone(timezone.utc)
                available = max(closed, _datetime(row["available_time"])) if row.get("available_time") else closed
                bar = Bar(
                    self.symbol, opened, closed, available,
                    *(float(row[key]) for key in ("open", "high", "low", "close", "volume")),
                )
                adjustment = row.get("adjustment")
                if adjustment not in (None, "", "raw", "split", "total_return"):
                    raise MarketDataError(f"unknown price adjustment {adjustment!r}")
                handled = adjustment in ("split", "total_return") or (adjustment == "raw" and self.accept_actions)
                for key in () if handled else ("dividend", "dividends", "split", "split_ratio", "stock_splits"):
                    if row.get(key) not in (None, "", 0, 0.0, "0", "0.0"):
                        value = float(row[key])
                        if not isfinite(value) or key in ("dividend", "dividends") or value != 1:
                            raise MarketDataError("corporate actions need an adjustment: choose split-adjusted, total-return or raw with accounting")
                adjusted = row.get("adjusted_close", row.get("adj_close"))
                if adjusted not in (None, "") and not adjustment:
                    factor = float(adjusted) / bar.close
                    if not isfinite(factor) or factor <= 0:
                        raise MarketDataError("invalid adjusted-price factor")
                    if previous_factor is not None and not isclose(factor, previous_factor, rel_tol=1e-5, abs_tol=1e-8):
                        raise MarketDataError("changing adjustment factors need an adjustment: choose split-adjusted, total-return or raw with accounting")
                    previous_factor = factor
            except (KeyError, TypeError, ValueError) as exc:
                raise MarketDataError(f"invalid daily bar for {self.symbol}: {exc}") from exc
            if previous is not None and bar.open_time <= previous.available_time:
                raise MarketDataError("bars must be ordered, unique and available before the next session opens")
            previous = bar
            yield bar
