"""Bulk data routes: symbol lists (indices, sectors, industries, SEC industries, watchlist) and multi-symbol pulls for every data feed."""
from __future__ import annotations

import re
from typing import Any, Optional

from flask import Blueprint, Response, jsonify, request

from quanterm.feeds.baskets import Baskets
from quanterm.feeds.bulk import FEEDS, BulkJobs
from quanterm.fundamentals.sec import SecConfigError, SecUnavailable

ID = re.compile(r'^[a-f0-9]{32}$')


def bulk_routes(store: Any, jobs: Optional[BulkJobs] = None, baskets: Optional[Baskets] = None) -> Blueprint:
    api = Blueprint('bulk', __name__)
    state = {'jobs': jobs, 'baskets': baskets}

    def runner() -> BulkJobs:
        if state['jobs'] is None:
            state['jobs'] = BulkJobs(store)
        return state['jobs']

    def lists() -> Baskets:
        if state['baskets'] is None:
            state['baskets'] = Baskets(store)
        return state['baskets']

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(SecConfigError)
    def needs_sec(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(SecUnavailable)
    def sec_down(exc):
        return jsonify(error=str(exc)), 502

    @api.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='not found'), 404

    def job_id(value: str) -> str:
        if not ID.match(value):
            raise KeyError(value)
        return value

    @api.get('/v1/data/baskets')
    def catalog() -> Response:
        return jsonify(lists().catalog())

    @api.get('/v1/data/baskets/sic')
    def sic_codes() -> Response:
        query = request.args.get('q', '').strip()[:60]
        return jsonify(codes=lists().sic_codes(query))

    @api.get('/v1/data/baskets/<path:key>')
    def basket(key: str) -> Response:
        if not re.fullmatch(r'[a-z0-9_]{2,40}|sic:\d{3,4}', key):
            raise KeyError(key)
        return jsonify(lists().get(key))

    @api.get('/v1/data/bulk/feeds')
    def feeds() -> Response:
        return jsonify(feeds=[{'key': key, 'label': spec['label'], 'params': spec['params'], 'max_symbols': spec.get('max_symbols', 600)} for key, spec in FEEDS.items()])

    @api.route('/v1/data/bulk', methods=['GET', 'POST'])
    def bulk() -> Response:
        if request.method == 'GET':
            return jsonify(jobs=runner().list())
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        basket = body.get('basket')
        if basket is not None and (not isinstance(basket, str) or len(basket) > 60):
            raise ValueError('basket must be a list key')
        return jsonify(runner().submit(str(body.get('feed')), body.get('symbols'), body.get('params') or {}, basket=basket)), 202

    @api.get('/v1/data/bulk/<key>')
    def job(key: str) -> Response:
        return jsonify(runner().get(job_id(key)))

    @api.post('/v1/data/bulk/<key>/cancel')
    def cancel(key: str) -> Response:
        return jsonify(runner().cancel(job_id(key)))

    @api.get('/v1/data/bulk/<key>/download')
    def download(key: str) -> Response:
        data, filename, mimetype = runner().download(job_id(key), request.args.get('format', 'csv'))
        return Response(data, mimetype=mimetype, headers={'Content-Disposition': f'attachment; filename="{filename}"', 'Cache-Control': 'no-store'})

    return api
