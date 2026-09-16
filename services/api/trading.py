"""Local live-session and paper-portfolio adapters."""
from flask import Blueprint, jsonify, request
from quanterm.feeds.live import LiveSessions
from quanterm.feeds.chart_history import ChartHistory
from quanterm.storage.multi import MultiBookStore


def trading_routes(store, hub):
    api = Blueprint('trading', __name__)
    live, books = LiveSessions(hub, history=ChartHistory(store, hub.sources)), MultiBookStore(store)

    def payload():
        value = request.get_json()
        if not isinstance(value, dict):
            raise ValueError('expected a JSON object')
        return value

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc):
        return jsonify(error='book or session not found'), 404

    @api.post('/v1/live-sessions')
    def start():
        data = payload()
        return jsonify(live.start(data.get('subscriptions'), data.get('interval', 60), data.get('lookback', 86400)))

    @api.get('/v1/live-sessions/<key>')
    def snapshot(key):
        return jsonify(live.snapshot(key))

    @api.post('/v1/live-sessions/<key>/stop')
    def stop(key):
        return jsonify(live.stop(key))

    @api.get('/v1/portfolio-books')
    def listing():
        return jsonify(books=books.list())

    @api.post('/v1/portfolio-books')
    def create():
        data = payload()
        return jsonify(books.create(data.get('name'), data.get('cash')))

    @api.get('/v1/portfolio-books/<key>')
    def detail(key):
        return jsonify(books.get(key))

    @api.post('/v1/portfolio-books/<key>/<action>')
    def update(key, action):
        return jsonify(books.update(key, action, payload()))

    return api
