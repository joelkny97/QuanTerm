from typing import Any, Iterable, Mapping

import pytest

from quanterm.core.market import MarketDataError
from quanterm.feeds.research import DailyBarFeed
from quanterm.feeds.datamanager import DataManager, DataRequest


def test_session_times_and_dst(daily_rows: list[dict[str, Any]]) -> None:
    rows = [dict(daily_rows[0], timestamp="2026-03-06"), dict(daily_rows[0], timestamp="2026-03-09")]
    first, second = DailyBarFeed(rows, symbol="TEST")
    assert first.open_time.hour == 14
    assert second.open_time.hour == 13
    assert first.available_time.hour == 21
    assert second.available_time.hour == 20


def test_explicit_times_override_session_assumption(daily_rows: list[dict[str, Any]]) -> None:
    row = dict(daily_rows[0], open_time="2026-01-05T14:30:00Z", close_time="2026-01-05T18:00:00Z")
    assert next(iter(DailyBarFeed([row], symbol="TEST"))).close_time.hour == 18


@pytest.mark.parametrize("mode", ["duplicate", "reverse", "late", "split", "dividend", "adjustment"])
def test_unsupported_data_is_rejected(daily_rows: list[dict[str, Any]], mode: str) -> None:
    rows = [dict(row) for row in daily_rows]
    if mode == "duplicate":
        rows.insert(1, rows[0])
    elif mode == "reverse":
        rows.reverse()
    elif mode == "late":
        rows[0]["available_time"] = "2026-01-07T22:00:00Z"
    elif mode == "split":
        rows[0]["split_ratio"] = 2
    elif mode == "dividend":
        rows[0]["dividend"] = 0.25
    else:
        rows[0]["adjusted_close"] = rows[0]["close"] / 2
        rows[1]["adjusted_close"] = rows[1]["close"]
    with pytest.raises(MarketDataError):
        list(DailyBarFeed(rows, symbol="TEST"))


def test_data_manager_preserves_known_actions(daily_rows: list[dict[str, Any]]) -> None:
    class Feed:
        def fetch_ohlcv(self, request: DataRequest) -> Iterable[Mapping[str, Any]]:
            return [dict(daily_rows[0], dividend=0.25)]
    dataset = DataManager({"test": Feed()}).get_ohlcv("TEST")
    assert dataset.rows[0]["dividend"] == 0.25
    with pytest.raises(MarketDataError, match="corporate actions"):
        list(DailyBarFeed(dataset, symbol="TEST"))
