import io
import json
import sqlite3
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import pytest

from quanterm.research import ResearchConfig, research_backtest
from quanterm.storage import ResearchStore
from quanterm.storage.export import export_rows
from services.api import create_app


def test_compressed_records_and_books_survive_reopen(tmp_path: Path, daily_rows: list[dict[str, Any]]) -> None:
    path = str(tmp_path / 'db.sqlite')
    store = ResearchStore(path)
    store.seed_watchlist()
    store.remove_ticker('AMZN', 'yahoo_quotes')
    store.save_ticker('TEST', 'yahoo_quotes')
    dataset_id = store.save_dataset({'symbol': 'TEST', 'rows': daily_rows}, source='fixture', kind='ohlcv')
    report = research_backtest(daily_rows, ResearchConfig('TEST', fast=1, slow=2))
    store.save_run('abc', report)
    copy = store.name_portfolio('abc', 'Research portfolio')
    restored = ResearchStore(path)
    restored.seed_watchlist()
    assert restored.dataset(dataset_id)['rows'] == daily_rows
    assert restored.run('abc') == report
    assert restored.book(copy, 'portfolios')['final'] == report['snapshots'][-1]
    assert restored.book('abc', 'orderbooks')['fills'] == report['fills']
    assert 'AMZN' not in [row['symbol'] for row in restored.tickers()]
    with restored.connect() as db:
        assert len(db.execute('SELECT body FROM runs').fetchone()[0]) < len(json.dumps(report))
    assert restored.dataset('missing') is None


@pytest.mark.parametrize('format', ['csv', 'json', 'jsonl', 'parquet', 'sqlite'])
def test_exports_preserve_sparse_corporate_actions(format: str, tmp_path: Path) -> None:
    rows = [{'symbol': 'TEST', 'close': 10.0}, {'symbol': 'TEST', 'close': 9.0, 'dividend': 1.0}]
    body, mime = export_rows(rows, format)
    assert body and mime
    if format == 'parquet':
        import pyarrow.parquet as pq
        assert pq.read_table(io.BytesIO(body)).to_pylist()[1]['dividend'] == 1
    elif format == 'sqlite':
        path = tmp_path / 'export.sqlite'; path.write_bytes(body)
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT dividend FROM data WHERE close=9').fetchone()[0] == 1
    else:
        assert b'dividend' in body


def test_completed_api_run_survives_new_app(daily_rows: list[dict[str, Any]]) -> None:
    app = create_app(); client = app.test_client()
    response = client.post('/v1/backtests/jobs', json={'rows': daily_rows, 'config': {'symbol': 'TEST', 'fast': 1, 'slow': 2}})
    key = response.json['id']
    jobs = app.extensions['research_jobs']
    deadline = monotonic() + 5
    while monotonic() < deadline and jobs.get(key)['status'] not in ('succeeded', 'failed'):
        sleep(.01)
    jobs.shutdown()
    second = create_app().test_client()
    assert second.get('/v1/runs/' + key).status_code == 200
    assert second.get('/v1/jobs/' + key).json['persisted']
    books = second.get('/v1/books').json
    assert books['portfolios'][0]['run_id'] == key
    assert books['orderbooks'][0]['run_id'] == key
    assert second.get(f'/v1/runs/{key}/tables/fills/csv').status_code == 200
    assert second.post('/v1/portfolios', json={'run_id': key, 'name': 'My book'}).status_code == 200


def test_dataset_and_watchlist_api(daily_rows: list[dict[str, Any]]) -> None:
    client = create_app().test_client()
    result = client.post('/v1/datasets', json={'symbol': 'TEST', 'rows': daily_rows, 'interval': '1d'})
    assert result.status_code == 200
    key = result.json['id']
    assert client.get('/v1/datasets/' + key).json['backtest_ready']
    assert client.get(f'/v1/datasets/{key}/export/sqlite').headers['Content-Disposition'].endswith('.sqlite"')
    assert client.get(f'/v1/datasets/{key}/export/invalid').status_code == 400
    assert client.post('/v1/watchlist', json={'symbol': 'TEST', 'source': 'yahoo_quotes'}).status_code == 200
    result = client.post('/v1/watchlist', json={'symbol': 'TEST', 'source': 'yahoo_quotes', 'action': 'remove'})
    assert 'TEST' not in [row['symbol'] for row in result.json['tickers']]
    assert client.post('/v1/watchlist', json={'symbol': '../x'}).status_code == 400


@pytest.mark.parametrize('format', ['csv', 'json', 'jsonl', 'parquet', 'sqlite'])
def test_cli_formats_roundtrip_through_upload(format: str, daily_rows: list[dict[str, Any]]) -> None:
    from quanterm.storage.imports import import_rows
    body, _ = export_rows(daily_rows, format)
    rows = import_rows(body, '.' + format)
    assert float(rows[0]['open']) == daily_rows[0]['open']
    client = create_app().test_client()
    response = client.post('/v1/data/import', data={'file': (io.BytesIO(body), 'history.' + format), 'symbol': 'TEST'}, content_type='multipart/form-data')
    assert response.status_code == 200
    assert response.json['backtest_ready']
    assert client.get('/v1/datasets/' + response.json['id']).json['rows'][0]['close'] == daily_rows[0]['close']
