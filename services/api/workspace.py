"""Thin endpoints for the source registry and persistent research records."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Blueprint, Response, jsonify, request

from quanterm.feeds.market_data import MarketDataProviderError
from quanterm.feeds.research import DailyBarFeed
from quanterm.feeds.workspace import ResearchDataHub, ticker
from quanterm.storage import ResearchStore
from quanterm.storage.export import export_rows
from quanterm.storage.imports import import_rows


def workspace_routes(store: ResearchStore, hub: ResearchDataHub) -> Blueprint:
    api = Blueprint('workspace', __name__)

    def payload() -> dict[str, Any]:
        value = request.get_json()
        if not isinstance(value, dict):
            raise ValueError('expected a JSON object')
        return value

    @api.errorhandler(ValueError)
    def bad_request(exc: ValueError) -> tuple[Response, int]:
        return jsonify(error=str(exc)), 400

    @api.errorhandler(MarketDataProviderError)
    def provider_error(exc: MarketDataProviderError) -> tuple[Response, int]:
        return jsonify(error=str(exc)), 502

    @api.get('/v1/sources')
    def sources() -> Response:
        return jsonify(sources=hub.sources.public(), configuration='Server configuration: QUANTERM_SOURCES_CONFIG; credentials are environment variables.')

    @api.get('/v1/watchlist')
    def watchlist() -> Response:
        return jsonify(tickers=store.tickers())

    @api.post('/v1/watchlist')
    def change_watchlist() -> Response:
        data = payload()
        symbol, source = ticker(data.get('symbol')), data.get('source', 'yahoo_quotes')
        if data.get('action') == 'remove':
            # Permit removing a saved source even if its credentials are no longer configured.
            store.remove_ticker(symbol, str(source))
        else:
            hub.sources.resolve(source, 'quotes')
            store.save_ticker(symbol, source)
        return jsonify(tickers=store.tickers())

    @api.post('/v1/data/quotes')
    def quotes() -> Response:
        data = payload()
        items = data.get('tickers', store.tickers())
        rows = hub.quotes(items) if items else []
        store.save_quotes(rows)
        for index, quote in enumerate(rows):
            if quote.get('status') == 'error':
                previous = store.latest_quote(quote.get('symbol', ''), quote.get('source', ''))
                if previous:
                    rows[index] = {**previous, 'status': 'stale', 'error': quote.get('error'), 'cached': True}
        return jsonify(quotes=rows)

    def capture(kind: str) -> Response:
        result = hub.options(payload()) if kind == 'options' else hub.stream(payload())
        result['id'] = store.save_dataset(result, source=result['source'], kind=kind)
        return jsonify(result)

    @api.post('/v1/data/options')
    def options() -> Response:
        return capture('options')

    @api.post('/v1/data/stream')
    def stream() -> Response:
        return capture('ticks')

    @api.post('/v1/data/import')
    def import_dataset() -> Response:
        uploaded = request.files.get('file')
        if uploaded is None:
            raise ValueError('select a dataset file')
        try:
            rows = import_rows(uploaded.read(900_001), Path(uploaded.filename or '').suffix, table=request.form.get('table', 'data'))
        except (ValueError, UnicodeError) as exc:
            raise ValueError(f'unable to import dataset: {exc}') from exc
        symbol = ticker(rows[0].get('symbol') or request.form.get('symbol'))
        ready, error = False, None
        try:
            bars = list(DailyBarFeed(rows, symbol=symbol))
            if len(bars) != len(rows):
                raise ValueError('all bars must belong to the selected symbol')
            ready = True
        except ValueError as exc:
            error = str(exc)
        data = {'symbol': symbol, 'source': 'imported', 'interval': '1d', 'rows': rows, 'bar_count': len(rows), 'backtest_ready': ready, 'validation_error': error}
        key = store.save_dataset(data, source='imported', kind='ohlcv')
        return jsonify(id=key, **data)

    @api.get('/v1/datasets')
    def datasets() -> Response:
        return jsonify(datasets=store.datasets())

    @api.post('/v1/datasets')
    def save_dataset() -> Response:
        data = payload()
        rows = data.get('rows')
        symbol = ticker(data.get('symbol'))
        if not isinstance(rows, list) or not 1 <= len(rows) <= 2000 or not all(isinstance(row, dict) for row in rows):
            raise ValueError('provide 1–2000 row objects')
        data['symbol'] = symbol
        data['backtest_ready'] = False
        if data.get('interval', '1d') == '1d':
            try:
                bars = list(DailyBarFeed(rows, symbol=symbol))
                if len(bars) != len(rows):
                    raise ValueError('all rows must match the dataset symbol')
                data['backtest_ready'], data['validation_error'] = True, None
            except ValueError as exc:
                data['validation_error'] = str(exc)
        key = store.save_dataset(data, source=str(data.get('source', 'imported'))[:80], kind='ohlcv')
        return jsonify(id=key)

    @api.get('/v1/datasets/<key>')
    def dataset(key: str) -> Any:
        result = store.dataset(key)
        return jsonify(result) if result is not None else (jsonify(error='dataset not found'), 404)

    def download(rows: list[dict[str, Any]], format: str, filename: str) -> Response:
        body, mime = export_rows(rows, format)
        response = Response(body, mimetype=mime)
        response.headers['Content-Disposition'] = f'attachment; filename="{filename}.{format}"'
        return response

    @api.get('/v1/datasets/<key>/export/<format>')
    def export_dataset(key: str, format: str) -> Any:
        data = store.dataset(key)
        if data is None:
            return jsonify(error='dataset not found'), 404
        return download(data['rows'], format, f'dataset-{key}')

    @api.get('/v1/reports')
    def reports() -> Response:
        return jsonify(reports=store.runs())

    @api.get('/v1/runs/<key>/tables/<table>/<format>')
    def export_report_table(key: str, table: str, format: str) -> Any:
        if table not in ('inputs', 'signals', 'fills', 'snapshots'):
            raise ValueError('choose inputs, signals, fills, or snapshots')
        report = store.run(key)
        if report is None:
            return jsonify(error='report not found'), 404
        return download(report[table], format, f'{table}-{key}')

    @api.get('/v1/books')
    def books() -> Response:
        return jsonify(store.books())

    @api.get('/v1/books/<kind>/<key>')
    def book(kind: str, key: str) -> Any:
        if kind not in ('portfolios', 'orderbooks'):
            raise ValueError('unknown book kind')
        result = store.book(key, kind)
        return jsonify(result) if result is not None else (jsonify(error='book not found'), 404)

    @api.post('/v1/portfolios')
    def portfolio() -> Response:
        data = payload()
        return jsonify(id=store.name_portfolio(str(data.get('run_id', '')), data.get('name', '')))

    return api
