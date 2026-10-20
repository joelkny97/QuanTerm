"""News and social feed routes."""
from __future__ import annotations

from typing import Any, Optional

from flask import Blueprint, Response, jsonify, request

from quanterm.core.instruments import validate_symbol
from quanterm.news import sources as feeds
from quanterm.news.service import METRICS, NewsService


def news_routes(store: Any, service: Optional[NewsService] = None) -> Blueprint:
    api = Blueprint('news', __name__)
    state = {'service': service}

    def news() -> NewsService:
        if state['service'] is None:
            state['service'] = NewsService(store)
        return state['service']

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError):
        return jsonify(error=str(exc)), 400

    @api.get('/v1/news/catalog')
    def catalog() -> Response:
        return jsonify(sources=feeds.catalog(), market_feeds=[{'key': key, 'label': label} for key, (label, _) in feeds.MARKET_FEEDS.items()],
                       metrics=[{'key': key, 'label': label} for key, label in METRICS.items()])

    @api.get('/v1/news/market')
    def market() -> Response:
        return jsonify(news().top_market(limit=min(int(request.args.get('limit', 30)), 100)))

    @api.get('/v1/news/<symbol>')
    def company(symbol: str) -> Response:
        """Fetch (at most every few minutes; refresh=1 forces), then return stored items and a summary."""
        symbol = validate_symbol(symbol)
        try:
            days = min(max(int(request.args.get('days', 30)), 1), 365)
        except ValueError as exc:
            raise ValueError('days must be a whole number') from exc
        kinds = [kind for kind in (request.args.get('kinds') or '').split(',') if kind in ('news', 'social')] or None
        status = news().fetch(symbol, force=request.args.get('refresh') == '1')
        items = news().items(symbol, days=days, kinds=kinds)
        return jsonify(symbol=symbol, status=status, summary=news().summary(symbol, items), items=items[:300],
                       note='Feeds show recent items; every fetch is stored, so history grows over time. Sentiment and tags come from a finance word list, not a language model.')

    @api.get('/v1/news/<symbol>/flow')
    def flow(symbol: str) -> Response:
        """Unusual Whales option-flow alerts (requires UW_API_TOKEN)."""
        symbol = validate_symbol(symbol)
        try:
            return jsonify(symbol=symbol, alerts=feeds.unusual_whales_flow(symbol))
        except LookupError as exc:
            return jsonify(error=str(exc), configure='UW_API_TOKEN'), 503

    return api
