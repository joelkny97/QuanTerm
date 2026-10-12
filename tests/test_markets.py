"""Instrument model, exchange sessions and the markets board API."""
from datetime import datetime, timezone

import pytest

from quanterm.core.calendar import session_close, session_state
from quanterm.core.instruments import exchanges, group_instruments, lookup, validate_symbol
from quanterm.feeds.markets import MarketBoard, _spark
from quanterm.storage.research import ResearchStore
from services.api import create_app


@pytest.mark.parametrize('symbol', ['aapl', 'BRK-B', 'BRK.B', '^GSPC', 'EURUSD=X', 'ES=F', 'BTC-USD', '000001.SS', 'DX-Y.NYB', '7203.T'])
def test_valid_symbols_cover_global_asset_classes(symbol: str) -> None:
    assert validate_symbol(symbol) == symbol.upper()


@pytest.mark.parametrize('symbol', ['', 'AAPL;DROP', '../etc', 'A B', '^', 'ES=Z', 'X' * 25, None, 'AAPL/'])
def test_invalid_symbols_are_rejected(symbol) -> None:
    with pytest.raises(ValueError):
        validate_symbol(symbol)


def test_lookup_uses_universe_then_infers_venue() -> None:
    assert lookup('^N225').timezone == 'Asia/Tokyo'
    assert lookup('eurusd=x').asset_class == 'fx'
    assert lookup('CL=F').exchange == 'CME'
    assert lookup('VOD.L').timezone == 'Europe/London'
    assert lookup('DOGE-USD').asset_class == 'crypto'
    assert lookup('MSFT').exchange == 'NYSE'
    regions = {item.region for item in group_instruments('indices')}
    assert regions == {'americas', 'emea', 'apac'}
    with pytest.raises(ValueError, match='unknown market group'):
        group_instruments('bonds')


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def test_sessions_follow_local_hours_breaks_and_24h_markets() -> None:
    venues = exchanges()
    assert session_state(venues['NYSE'], at('2026-10-12T10:00:00-04:00'))['state'] == 'open'
    assert session_state(venues['NYSE'], at('2026-10-12T16:00:00-04:00'))['state'] == 'closed'
    assert session_state(venues['TSE'], at('2026-10-13T12:00:00+09:00'))['state'] == 'break'
    assert session_state(venues['HKEX'], at('2026-10-13T10:00:00+08:00'))['local_time'] == '10:00'
    assert session_state(venues['FX'], at('2026-10-11T16:59:00-04:00'))['state'] == 'closed'  # Sunday before the open
    assert session_state(venues['FX'], at('2026-10-11T17:00:00-04:00'))['state'] == 'open'
    assert session_state(venues['CME'], at('2026-10-13T17:30:00-04:00'))['state'] == 'break'
    assert session_state(venues['CRYPTO'], at('2026-10-10T03:00:00+00:00'))['state'] == 'open'
    assert session_close(venues['LSE']).strftime('%H:%M') == '16:30'


def fake_snapshot(symbol: str) -> dict:
    if symbol == '^FAIL':
        raise ConnectionError('provider down')
    base = 100 + len(symbol)
    rows = [{'timestamp': f'2026-10-12T14:{i:02d}:00+00:00', 'open': base, 'high': base + 1, 'low': base - 1, 'close': base + i / 10, 'volume': 10} for i in range(60)]
    return {'symbol': symbol, 'price': base + 5.9, 'previous_close': base, 'change': 5.9, 'change_percent': 5.9 / base * 100,
            'timestamp': '2026-10-12T15:00:00+00:00', 'currency': 'USD', 'rows': rows}


def test_board_caches_and_marks_stale_quotes() -> None:
    calls, now = [], [0.0]
    def fetch(symbol):
        calls.append(symbol)
        if len(calls) > 1:
            raise ConnectionError('down')
        return fake_snapshot(symbol)
    board = MarketBoard(fetch=fetch, clock=lambda: now[0])
    assert board.snapshot('^GSPC')['status'] == 'ok'
    assert board.snapshot('^GSPC')['status'] == 'ok' and len(calls) == 1
    now[0] = 31
    assert board.snapshot('^GSPC')['status'] == 'stale'
    assert len(_spark(fake_snapshot('X')['rows'])) == 48


def test_markets_api(tmp_path) -> None:
    client = create_app(store=ResearchStore(tmp_path / 'm.sqlite3'), board=MarketBoard(fetch=fake_snapshot)).test_client()
    overview = client.get('/v1/markets/overview?group=indices').json
    assert len(overview['rows']) == 21
    row = overview['rows'][0]
    assert row['symbol'] == '^GSPC' and row['status'] == 'ok' and len(row['spark']) == 48 and 'rows' not in row
    assert row['session']['state'] in ('open', 'closed', 'break')
    custom = client.get('/v1/markets/overview?symbols=AAPL,EURUSD=X,^FAIL').json['rows']
    assert [r['status'] for r in custom] == ['ok', 'ok', 'error']
    assert client.get('/v1/markets/overview?group=bonds').status_code == 400
    assert client.get('/v1/markets/overview?symbols=' + ','.join(['AAPL'] * 25)).status_code == 400
    detail = client.get('/v1/instruments/^N225').json
    assert detail['timezone'] == 'Asia/Tokyo' and len(detail['rows']) == 60
    assert client.get('/v1/instruments/bad;symbol').status_code == 400
    sessions = client.get('/v1/markets/sessions').json['sessions']
    assert {s['code'] for s in sessions} >= {'NYSE', 'LSE', 'TSE', 'FX', 'CRYPTO'}
    assert set(client.get('/v1/markets/universe').json['groups']) >= {'indices', 'fx', 'rates', 'commodities', 'crypto', 'futures'}
