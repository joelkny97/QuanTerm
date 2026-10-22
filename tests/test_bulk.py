import csv
import io
import time
import zipfile

import pytest
from flask import Flask

from quanterm.feeds.baskets import Baskets
from quanterm.feeds.bulk import BulkJobs, Fetchers, validate
from services.api.bulk import bulk_routes


class FakeFetchers(Fetchers):
    def __init__(self):
        super().__init__(None)

    def history(self, symbol, params):
        if symbol == 'BAD':
            raise RuntimeError('provider said no')
        return [{'symbol': symbol, 'date': '2026-10-01', 'close': 10.0}, {'symbol': symbol, 'date': '2026-10-02', 'close': 11.0}]

    def fundamentals(self, symbol, params):
        return [] if symbol == 'EMPTY' else [{'symbol': symbol, 'metric': 'revenue', 'value': 5, 'period': params.get('period', 'Q')}]

    def quotes(self, symbols):
        return {symbol: [{'symbol': symbol, 'price': 1.5}] for symbol in symbols if symbol != 'NOQ'}


class FakeBaskets(Baskets):
    def get(self, key):
        if key == 'sp500':
            return {'key': 'sp500', 'label': 'S&P 500', 'symbols': ['AAPL', 'MSFT'], 'as_of': '2026-06-30', 'source': 'test', 'unmatched': 0}
        raise KeyError(key)


def wait(jobs, job_id):
    for _ in range(200):
        job = jobs.get(job_id)
        if job['status'] not in ('queued', 'running'):
            return job
        time.sleep(0.01)
    raise AssertionError('job did not finish')


def test_validate():
    assert validate('history', ['aapl', 'AAPL', 'msft'], {'start': '2026-01-01'}) == {'symbols': ['AAPL', 'MSFT'], 'params': {'start': '2026-01-01'}}
    for feed, symbols, params in [('nope', ['A'], {}), ('history', [], {}), ('history', ['A'], {'period': 'Q'}), ('fundamentals', ['A'], {'period': 'M'}),
                                  ('history', ['A'], {'start': '2026-02-01', 'end': '2026-01-01'}), ('options_chain', [f'S{i}' for i in range(101)], {})]:
        with pytest.raises(ValueError):
            validate(feed, symbols, params)


def test_job_records_failures_and_downloads(tmp_path):
    jobs = BulkJobs(None, root=str(tmp_path), fetchers=FakeFetchers())
    job = wait(jobs, jobs.submit('history', ['AAPL', 'BAD', 'MSFT'], {}, basket='sp500')['id'])
    assert job['status'] == 'partial' and job['rows'] == 4 and job['done'] == 3
    assert job['results']['BAD'] == {'ok': False, 'rows': 0, 'error': 'RuntimeError: provider said no'}
    data, name, mime = jobs.download(job['id'], 'csv')
    rows = list(csv.DictReader(io.StringIO(data.decode())))
    assert name.startswith('history-sp500-') and mime == 'text/csv' and [row['symbol'] for row in rows] == ['AAPL', 'AAPL', 'MSFT', 'MSFT']
    data, name, _ = jobs.download(job['id'], 'zip')
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert name.endswith('.zip') and sorted(n.split('/')[1] for n in names) == ['AAPL.csv', 'MSFT.csv', 'manifest.json']
    # finished jobs survive a restart
    assert BulkJobs(None, root=str(tmp_path), fetchers=FakeFetchers()).get(job['id'])['status'] == 'partial'


def test_quotes_and_empty_results(tmp_path):
    jobs = BulkJobs(None, root=str(tmp_path), fetchers=FakeFetchers())
    job = wait(jobs, jobs.submit('quotes', ['AAPL', 'NOQ'])['id'])
    assert job['status'] == 'partial' and job['results']['NOQ']['error'] == 'no quote'
    job = wait(jobs, jobs.submit('fundamentals', ['EMPTY'], {'period': 'FY'})['id'])
    assert job['status'] == 'failed' and job['results']['EMPTY']['error'] == 'no data for this symbol'
    with pytest.raises(ValueError, match='no data'):
        jobs.download(job['id'])


def test_routes(tmp_path):
    app = Flask(__name__)
    jobs = BulkJobs(None, root=str(tmp_path), fetchers=FakeFetchers())
    app.register_blueprint(bulk_routes(None, jobs, FakeBaskets()))
    client = app.test_client()
    catalog = client.get('/v1/data/baskets').get_json()
    assert any(b['key'] == 'sp500' for g in catalog['groups'] for b in g['baskets'])
    assert client.get('/v1/data/baskets/sp500').get_json()['symbols'] == ['AAPL', 'MSFT']
    assert client.get('/v1/data/baskets/unknown').status_code == 404
    assert client.get('/v1/data/baskets/../etc').status_code == 404
    assert {f['key'] for f in client.get('/v1/data/bulk/feeds').get_json()['feeds']} >= {'history', 'fundamentals', 'options_chain'}
    assert client.post('/v1/data/bulk', json={'feed': 'history', 'symbols': []}).status_code == 400
    response = client.post('/v1/data/bulk', json={'feed': 'history', 'symbols': ['AAPL'], 'basket': 'sp500'})
    assert response.status_code == 202
    job = wait(jobs, response.get_json()['id'])
    assert client.get('/v1/data/bulk').get_json()['jobs'][0]['id'] == job['id']
    download = client.get(f"/v1/data/bulk/{job['id']}/download?format=zip")
    assert download.status_code == 200 and 'attachment' in download.headers['Content-Disposition']
    assert client.get(f"/v1/data/bulk/{job['id']}/download?format=xml").status_code == 400
    assert client.get('/v1/data/bulk/not-an-id').status_code == 404
