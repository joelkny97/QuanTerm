from dataclasses import replace
from datetime import timedelta

import pytest

from quanterm.core.market import Bar, MarketDataError


@pytest.mark.parametrize("changes", [
    {"close": float("nan")}, {"open": 0}, {"low": 12}, {"volume": -1},
    {"volume": float("inf")}, {"symbol": "test"},
])
def test_bar_rejects_invalid_market_data(bar: Bar, changes: dict) -> None:
    with pytest.raises(MarketDataError):
        replace(bar, **changes)


def test_bar_availability_cannot_precede_close(bar: Bar) -> None:
    with pytest.raises(MarketDataError):
        replace(bar, available_time=bar.close_time - timedelta(seconds=1))
    with pytest.raises(MarketDataError):
        replace(bar, open_time=bar.open_time.replace(tzinfo=None))
