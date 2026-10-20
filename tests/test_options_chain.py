"""Cboe delayed option chains: OCC parsing, nearest expiration, index names and Yahoo fallback."""
from __future__ import annotations

import io
import json

import pytest

from quanterm.feeds.options import cboe_symbol, fetch_chain, parse_contract

PAYLOAD = {'timestamp': '2026-10-20 11:38:59', 'data': {'current_price': 100.0, 'iv30': 25.0, 'options': [
    {'option': 'TEST991217C00095000', 'bid': 6.0, 'ask': 6.4, 'iv': 0.3, 'delta': 0.6, 'gamma': 0.02, 'theta': -0.01, 'vega': 0.1, 'theo': 6.2, 'volume': 10, 'open_interest': 100, 'last_trade_price': 6.1},
    {'option': 'TEST991217P00105000', 'bid': 5.0, 'ask': 5.5, 'iv': 0.31, 'delta': -0.6, 'volume': 3, 'open_interest': 50, 'last_trade_price': 5.2},
    {'option': 'TEST991231C00100000', 'bid': 3.0, 'ask': 3.2, 'iv': 0.28},
    {'option': 'garbage', 'bid': 1},
]}}


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def opener(seen: list):
    def run(request, timeout):
        seen.append(request.full_url)
        return Response(json.dumps(PAYLOAD).encode())
    return run


def test_occ_symbols_and_index_names() -> None:
    assert parse_contract('AAPL261019C00245000') == {'expiration': '2026-10-19', 'option_type': 'call', 'strike': 245.0}
    assert parse_contract('BRKB270115P00412500')['strike'] == 412.5 and parse_contract('nope') is None
    assert cboe_symbol('^GSPC') == '_SPX' and cboe_symbol('brk.b') == 'BRK/B' and cboe_symbol('AAPL') == 'AAPL'


def test_nearest_expiration_with_greeks_and_moneyness() -> None:
    seen: list = []
    chain = fetch_chain('test', opener=opener(seen))
    assert seen[0].endswith('/TEST.json') and chain['expiration'] == '2099-12-17' and chain['expirations'] == ['2099-12-17', '2099-12-31']
    call, put = chain['rows']
    assert call['option_type'] == 'call' and call['mid'] == pytest.approx(6.2) and call['in_the_money'] and call['delta'] == 0.6
    assert put['in_the_money'] and put['strike'] == 105.0
    assert [row['strike'] for row in fetch_chain('test', expiration='2099-12-31', opener=opener([]))['rows']] == [100.0]
    with pytest.raises(ValueError, match='next expirations'):
        fetch_chain('test', expiration='2099-12-18', opener=opener([]))


def test_yahoo_source_falls_back_to_cboe(monkeypatch) -> None:
    from quanterm.feeds import options as cboe
    from quanterm.feeds.workspace import ResearchDataHub
    monkeypatch.setattr(cboe, 'fetch_chain', lambda symbol, expiration=None: {**fetch_chain(symbol, expiration=expiration, opener=opener([]))})

    class Failing:
        def fetch_options(self, *args, **kwargs):
            raise RuntimeError('HTTP 429')

    monkeypatch.setattr('quanterm.feeds.workspace.DEFAULT_PROVIDER_REGISTRY', type('Registry', (), {'get': staticmethod(lambda name: Failing())})())
    result = ResearchDataHub().options({'symbol': 'TEST', 'source': 'yahoo_options'})
    assert result['provider'] == 'Cboe' and result['bar_count'] == 2 and 'Yahoo options were unavailable' in result['note']
    assert ResearchDataHub().options({'symbol': 'TEST'})['source'] == 'cboe_options'
