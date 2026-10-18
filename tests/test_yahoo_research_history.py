"""Yahoo history must remain usable without hiding corporate actions."""
import io
import json
from typing import Any
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from quanterm.cli.download_yahoo_history import main
from quanterm.feeds import FileDataFeed
from quanterm.feeds.api import _parse_yahoo_chart
from quanterm.feeds.research import DailyBarFeed


def chart(events: dict[str, Any]) -> dict[str, Any]:
    return {'chart': {'result': [{
        'timestamp': [1672756200, 1672842600],
        'events': events,
        'indicators': {'quote': [{
            'open': [100, 100], 'high': [102, 102], 'low': [99, 99],
            'close': [101, 101], 'volume': [1000, 1000],
        }]},
    }], 'error': None}}


@pytest.mark.parametrize('events, key, value', [
    ({'dividends': {'x': {'date': 1672842600, 'amount': 0.5}}}, 'dividend', 0.5),
    ({'splits': {'x': {'date': 1672842600, 'numerator': 20, 'denominator': 1}}}, 'split_ratio', 20),
])
def test_actions_survive_missing_adjusted_close(events: dict[str, Any], key: str, value: float) -> None:
    rows = list(_parse_yahoo_chart('TEST', chart(events)))
    assert key not in rows[0]
    assert rows[1][key] == value
    with pytest.raises(ValueError, match='corporate actions'):
        list(DailyBarFeed(rows, symbol='TEST'))


def test_download_cli_supplies_url_and_retains_actions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_open(request: Any, timeout: float = 20) -> io.StringIO:
        parsed = urlparse(request.full_url)
        assert parsed.netloc == 'query1.finance.yahoo.com'
        assert parsed.path == '/v8/finance/chart/TEST'
        assert parse_qs(parsed.query)['events'] == ['history|div|split']
        return io.StringIO(json.dumps(chart({'dividends': {'x': {'date': 1672842600, 'amount': .5}}})))
    monkeypatch.setattr('urllib.request.urlopen', fake_open)
    output = tmp_path / 'history.csv'
    main(['--symbol', 'TEST', '--start', '2023-01-01', '--end', '2023-01-05', '--output', str(output)])
    rows = list(FileDataFeed(output))
    assert len(rows) == 2
    assert float(rows[1]['dividend']) == .5
    with pytest.raises(ValueError, match='corporate actions'):
        list(DailyBarFeed(rows, symbol='TEST'))


def test_actions_on_closed_days_move_to_the_next_session() -> None:
    from quanterm.feeds.api import _parse_yahoo_chart
    payload = {'chart': {'result': [{
        'timestamp': [1000000000 - 86400 * 2, 1000000000 + 86400 * 7],  # 2001-09-07 and 2001-09-16 sessions
        'indicators': {'quote': [{'open': [1, 1], 'high': [1, 1], 'low': [1, 1], 'close': [1, 1], 'volume': [1, 1]}]},
        'events': {'dividends': {'x': {'date': 1000000000 + 86400 * 3, 'amount': 0.18}}},
    }]}}
    rows = list(_parse_yahoo_chart('KO', payload))
    assert 'dividend' not in rows[0] and rows[1]['dividend'] == 0.18
