from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from quanterm.core.market import Bar


@pytest.fixture
def daily_rows() -> list[dict[str, Any]]:
    dates = ("2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09", "2026-01-12")
    opens, closes = (10, 12, 14, 10, 8, 9), (11, 13, 9, 8, 10, 12)
    return [dict(symbol="TEST", timestamp=day, open=o, high=max(o, c) + 1, low=min(o, c) - 1, close=c, volume=1000) for day, o, c in zip(dates, opens, closes)]


@pytest.fixture
def bar() -> Bar:
    opened = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
    closed = opened + timedelta(hours=6, minutes=30)
    return Bar("TEST", opened, closed, closed, 10, 12, 9, 11, 1000)


@pytest.fixture(autouse=True)
def isolated_research_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never write to the user's persistent research database or graph."""
    monkeypatch.setenv('QUANTERM_DB_PATH', str(tmp_path / 'research.sqlite3'))
    monkeypatch.setenv('QUANTERM_HISTORY_CACHE', 'off')
    monkeypatch.setenv('QUANTERM_AUTOQUANT_KNOWLEDGE', 'keyword')  # never download or call an embedding model in tests
    monkeypatch.setenv('QUANTERM_GRAPH_PATH', str(tmp_path / 'graph.kuzu'))
    monkeypatch.delenv('QUANTERM_GRAPH_URL', raising=False)


@pytest.fixture(autouse=True)
def single_user_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests exercise features, not sign-in: they run as the built-in local user. tests/test_users.py turns auth on."""
    monkeypatch.setenv('QUANTERM_AUTH', 'off')


@pytest.fixture(autouse=True)
def offline_ticker_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """The assistant reads lowercase tickers against the SEC list; tests use a small fixed list instead of the network."""
    from quanterm.llm.agent import router
    monkeypatch.setattr(router, '_known', {'AAPL', 'MSFT', 'TTWO', 'NVDA', 'AMD', 'ALL', 'NOW'})
