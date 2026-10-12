"""Data connector routes: files, URLs, FRED and crypto exchanges. Imports are saved as datasets."""
import json

from flask import Blueprint, jsonify, request

from quanterm.feeds import connectors

PREVIEW_ROWS = 1500


def _preview(rows):
    if len(rows) <= PREVIEW_ROWS:
        return rows
    step = len(rows) / PREVIEW_ROWS
    return [rows[int(i * step)] for i in range(PREVIEW_ROWS - 1)] + [rows[-1]]


def connector_routes(store):
    api = Blueprint('connectors', __name__)

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('expected a JSON object')
        return data

    def save(dataset):
        key = store.save_dataset(dataset, source=dataset['source'], kind=dataset['kind'])
        summary = {k: v for k, v in dataset.items() if k != 'rows'}
        return jsonify(id=key, **summary, preview=_preview(dataset['rows'])), 201

    def mapping(value):
        if value in (None, '', {}):
            return None
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
            raise ValueError('mapping must map fields to column names')
        return {k: v for k, v in value.items() if v}

    @api.get('/v1/connectors')
    def catalog():
        return jsonify(connectors.catalog())

    @api.post('/v1/connectors/url')
    def from_url():
        data = body()
        return save(connectors.from_url(data.get('url'), symbol=data.get('symbol'), fmt=data.get('format') or None, mapping=mapping(data.get('mapping'))))

    @api.post('/v1/connectors/upload')
    def upload():
        file = request.files.get('file')
        if file is None:
            raise ValueError('choose a file')
        return save(connectors.from_file(file.read(connectors.MAX_BYTES + 1), file.filename or 'upload.csv',
                                         symbol=request.form.get('symbol'), mapping=mapping(request.form.get('mapping'))))

    @api.post('/v1/connectors/fred')
    def fred():
        data = body()
        return save(connectors.from_fred(data.get('series_id'), data.get('start') or None, data.get('end') or None))

    @api.post('/v1/connectors/crypto')
    def crypto():
        data = body()
        return save(connectors.from_crypto(data.get('exchange'), data.get('pair'), data.get('timeframe', '1d'), data.get('start') or None, data.get('end') or None))

    return api
