"""Data connectors: parsing, column detection, URL guards, FRED and crypto paging (no network)."""
import io
from contextlib import contextmanager

import pandas as pd
import pytest

from quanterm.feeds import connectors
from quanterm.feeds.connectors import ConnectorError, fetch_url, from_crypto, from_fred, from_url, normalize, read_table
from quanterm.storage.research import ResearchStore
from services.api import create_app

CSV = b"Date,Open,High,Low,Close,Volume\n2024-01-02,10,11,9,10.5,100\n2024-01-03,10.5,12,10,11.5,120\n2024-01-03,10.5,12,10,11.6,125\n2024-01-04,,,,bad,1\n"


def test_normalize_detects_ohlcv_and_dedupes() -> None:
    parsed = normalize(read_table(CSV, 'csv'), symbol='AAA')
    assert parsed['kind'] == 'ohlcv' and parsed['interval'] == '1d'
    assert [row['close'] for row in parsed['rows']] == [10.5, 11.6], 'later duplicates win; unparseable rows drop'
    assert parsed['mapping'] == {'timestamp': 'Date', 'close': 'Close', 'open': 'Open', 'high': 'High', 'low': 'Low', 'volume': 'Volume'}


def test_single_value_series_and_explicit_mapping() -> None:
    frame = pd.DataFrame({'when': ['2024-01-01', '2024-02-01'], 'cpi': [300.1, 301.2], 'note': ['a', 'b']})
    parsed = normalize(frame, symbol='CPI', mapping={'timestamp': 'when'})
    assert parsed['kind'] == 'series' and parsed['rows'][1]['open'] == parsed['rows'][1]['close'] == 301.2
    with pytest.raises(ConnectorError, match="column 'nope' not found"):
        normalize(frame, symbol='CPI', mapping={'timestamp': 'nope'})
    with pytest.raises(ConnectorError, match='date/timestamp'):
        normalize(pd.DataFrame({'x': [1]}), symbol='CPI')


def test_excel_parquet_and_jsonl_round_trip() -> None:
    frame = pd.DataFrame({'date': pd.date_range('2024-01-01', periods=3), 'close': [1.0, 2.0, 3.0]})
    for fmt, writer in (('xlsx', lambda b: frame.to_excel(b, index=False)), ('parquet', lambda b: frame.to_parquet(b)), ('jsonl', lambda b: b.write(frame.to_json(orient='records', lines=True, date_format='iso').encode()))):
        buffer = io.BytesIO(); writer(buffer)
        assert len(normalize(read_table(buffer.getvalue(), fmt), symbol='X')['rows']) == 3, fmt


@pytest.mark.parametrize('url', ['http://127.0.0.1/data.csv', 'http://localhost:5001/health', 'http://10.0.0.5/x.csv', 'file:///etc/passwd', 'https://user:pw@example.com/a.csv', 'ftp://example.com/a.csv'])
def test_urls_to_private_hosts_or_other_schemes_are_refused(url) -> None:
    with pytest.raises(ConnectorError):
        fetch_url(url)


class Response(io.BytesIO):
    def __init__(self, body: bytes, content_type: str = 'text/csv') -> None:
        super().__init__(body)
        self.headers = {'Content-Type': content_type}
    def __enter__(self): return self
    def __exit__(self, *exc): return False


def test_from_url_uses_extension_or_content_type(monkeypatch) -> None:
    monkeypatch.setattr(connectors, '_public_host', lambda host: None)
    result = from_url('https://data.example.com/prices', symbol='aaa', opener=lambda request, timeout: Response(CSV))
    assert result['symbol'] == 'AAA' and result['provider'] == 'data.example.com' and result['backtest_ready']
    with pytest.raises(ConnectorError, match='25 MB'):
        from_url('https://data.example.com/big.csv', symbol='AAA', opener=lambda request, timeout: Response(b'x' * (connectors.MAX_BYTES + 2)))


def test_fred_csv_handles_gaps_and_date_range() -> None:
    body = b'observation_date,DGS10\n2024-01-01,.\n2024-01-02,3.95\n2024-01-03,3.91\n2024-02-01,4.02\n'
    seen = {}
    def opener(request, timeout):
        seen['url'] = request.full_url
        return Response(body)
    result = from_fred('dgs10', '2024-01-01', '2024-01-31', opener=opener)
    assert 'fredgraph.csv?id=DGS10' in seen['url']
    assert result['kind'] == 'series' and [r['close'] for r in result['rows']] == [3.95, 3.91]
    assert result['provenance']['title'] == '10-year Treasury yield'


def test_crypto_pages_until_the_end_date() -> None:
    day = 86_400_000
    start = int(pd.Timestamp('2024-01-01', tz='UTC').timestamp() * 1000)
    class Client:
        calls = 0
        def fetch_ohlcv(self, pair, timeframe, since, limit):
            Client.calls += 1
            return [[since + i * day, 1, 2, 0.5, 1.5, 10] for i in range(3)]
    result = from_crypto('binance', 'btc/usdt', '1d', '2024-01-01', '2024-01-07', client=Client())
    assert result['symbol'] == 'BTC-USDT' and result['bar_count'] == 7 and Client.calls == 3
    assert result['rows'][0]['timestamp'] == '2024-01-01' and result['backtest_ready']
    with pytest.raises(ConnectorError, match='exchange'):
        from_crypto('mtgox', 'BTC/USD')


def test_connector_api_upload_and_fred(tmp_path, monkeypatch) -> None:
    store = ResearchStore(tmp_path / 'c.sqlite3')
    client = create_app(store=store).test_client()
    assert 'xlsx' in client.get('/v1/connectors').json['formats']
    response = client.post('/v1/connectors/upload', data={'file': (io.BytesIO(CSV), 'prices.csv'), 'symbol': 'UPL'}, content_type='multipart/form-data')
    assert response.status_code == 201 and response.json['bar_count'] == 2 and 'rows' not in response.json
    assert store.dataset(response.json['id'])['provenance'] == {'filename': 'prices.csv'}
    assert client.post('/v1/connectors/upload', data={'file': (io.BytesIO(CSV), 'p.csv'), 'symbol': 'bad;sym'}, content_type='multipart/form-data').status_code == 400
    monkeypatch.setattr(connectors, 'from_fred', lambda series, start, end: connectors.dataset('UNRATE', 'FRED', 'fred', normalize(pd.DataFrame({'date': ['2024-01-01'], 'value': [3.7]}), symbol='UNRATE'), {}))
    saved = client.post('/v1/connectors/fred', json={'series_id': 'UNRATE'}).json
    assert {d['id']: d for d in client.get('/v1/datasets').json['datasets']}[saved['id']]['kind'] == 'series'
