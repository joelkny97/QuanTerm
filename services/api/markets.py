"""Market board routes: curated universe, group snapshots, sessions and instrument detail."""
from flask import Blueprint, jsonify, request

from quanterm.core.calendar import session_state
from quanterm.core.instruments import exchanges, universe
from quanterm.feeds.markets import MarketBoard


def market_routes(board=None):
    api = Blueprint('markets', __name__)
    board = board or MarketBoard()

    @api.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @api.get('/v1/markets/universe')
    def market_universe():
        data = universe()
        return jsonify(groups={name: {'label': group['label'], 'regions': group.get('regions'), 'symbols': [item['symbol'] for item in group['instruments']]}
                               for name, group in data['groups'].items()})

    @api.get('/v1/markets/overview')
    def overview():
        symbols = request.args.get('symbols')
        if symbols:
            return jsonify(board.symbols([value for value in symbols.split(',') if value]))
        return jsonify(board.group(request.args.get('group', 'indices')))

    @api.get('/v1/markets/sessions')
    def sessions():
        return jsonify(sessions=[{'code': code, 'name': venue['name'], 'region': venue['region'], 'timezone': venue['timezone'], **session_state(venue)}
                                 for code, venue in exchanges().items()])

    @api.get('/v1/instruments/<path:symbol>')
    def instrument(symbol):
        return jsonify(board.instrument(symbol))

    return api
