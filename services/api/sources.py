"""Settings → Data sources: the one place market-data providers are configured.

GET is open to every signed-in user (pages build their source pickers from it). Changing a provider, its key or the
defaults needs ``sources.manage``. Keys are stored encrypted and never returned; only whether one is set, where it comes
from (settings or environment) and its last four characters are.
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any, Dict

from flask import Blueprint, Response, g, jsonify, request

from quanterm.core import secrets
from quanterm.datasources import catalog
from quanterm.datasources import settings as config
from quanterm.feeds.sources import ApiDataSources


def source_routes(store: Any) -> Blueprint:
    api = Blueprint('data_sources', __name__)
    saved = config.DataSourceSettings(store)
    registry = ApiDataSources()

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(KeyError)
    def missing(exc: KeyError):
        return jsonify(error='unknown data provider'), 404

    def describe(key: str) -> Dict[str, Any]:
        provider = catalog.PROVIDERS[key]
        spec = provider.credential
        origin = config.credential_origin(key)
        value = config.credential(spec.env) if spec and origin else None
        enabled = config.provider_enabled(key)
        status = 'off' if not enabled else 'ready' if (not spec or origin) else 'optional' if not spec.required else 'needs_key'
        return {
            'key': key, 'label': provider.label, 'capabilities': list(provider.capabilities), 'summary': provider.summary, 'website': provider.website,
            'signup': provider.signup, 'limits': provider.limits, 'enabled': enabled, 'status': status,
            'credential': {'label': spec.label, 'env': spec.env, 'required': spec.required, 'secret': spec.secret, 'origin': origin,
                           'hint': (secrets.hint(value) if spec.secret else value) if value else None} if spec else None,
            'sources': [source.id for source in catalog.SOURCES.values() if source.provider == key],
        }

    def view() -> Dict[str, Any]:
        user = g.get('user') or {}
        return {'providers': [describe(key) for key in catalog.PROVIDERS], 'sources': registry.public(),
                'defaults': {kind: config.default_source(kind) for kind in catalog.KINDS}, 'kinds': list(catalog.KINDS),
                'can_manage': 'sources.manage' in (user.get('permissions') or [])}

    @api.get('/v1/data-sources')
    def overview() -> Response:
        return jsonify(view())

    @api.patch('/v1/data-sources/<key>')
    def change(key: str) -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        saved.update(key, enabled=body.get('enabled') if 'enabled' in body else None, credential=body.get('credential'), clear=bool(body.get('clear')),
                     by=(g.get('user') or {}).get('username'))
        return jsonify(provider=describe(key), **{k: v for k, v in view().items() if k != 'providers'})

    @api.put('/v1/data-sources/defaults')
    def defaults() -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not body:
            raise ValueError('send {kind: source} pairs')
        for kind, source in body.items():
            status = registry.status(source) if source in catalog.SOURCES else {'configured': False, 'reason': 'unknown source'}
            if not status['configured']:
                raise ValueError(f"{source} cannot be the {kind} default yet: {status['reason']}")
            saved.set_default(kind, source, by=(g.get('user') or {}).get('username'))
        return jsonify(view())

    @api.post('/v1/data-sources/<key>/test')
    def test(key: str) -> Response:
        """A small live request with the current settings: proves the key works and the provider answers."""
        provider = catalog.PROVIDERS[key]
        started = time.monotonic()
        try:
            detail = _probe(key, registry)
            ok = True
        except Exception as exc:  # any provider failure is the answer to "does it work?"
            detail, ok = f'{type(exc).__name__}: {exc}'[:300], False
        return jsonify(provider=key, label=provider.label, ok=ok, detail=detail, ms=int((time.monotonic() - started) * 1000))

    return api


def _probe(key: str, registry: ApiDataSources) -> str:
    from quanterm.feeds.api import DEFAULT_PROVIDER_REGISTRY
    sources = [source for source in catalog.SOURCES.values() if source.provider == key]
    history = next((source for source in sources if source.kind == 'history'), None)
    quotes = next((source for source in sources if source.kind == 'quotes'), None)
    if history:
        cfg = registry.resolve(history.id, 'history')
        end = date.today()
        rows = list(DEFAULT_PROVIDER_REGISTRY.get(cfg['provider']).fetch_ohlcv('AAPL', (end - timedelta(days=10)).isoformat(), end.isoformat(), '1d', cfg,
                                                                             timeout=15, max_retries=0))
        if not rows:
            raise RuntimeError('the provider answered with no AAPL bars for the last ten days')
        return f"AAPL: {len(rows)} daily bars, last close {rows[-1]['close']} on {str(rows[-1]['timestamp'])[:10]}"
    if quotes:
        from quanterm.feeds.workspace import ResearchDataHub
        quote = ResearchDataHub(registry).quote({'symbol': 'AAPL', 'source': quotes.id})
        if quote.get('status') != 'ok':
            raise RuntimeError(quote.get('error') or 'no quote')
        return f"AAPL quote {quote['price']} at {quote.get('timestamp')}"
    if key == 'cboe':
        from quanterm.feeds.options import fetch_chain
        chain = fetch_chain('AAPL')
        return f"AAPL chain: {len(chain['rows'])} contracts expiring {chain['expiration']}"
    if key == 'fred':
        from quanterm.feeds.connectors import from_fred
        found = from_fred('DGS10', start=(date.today() - timedelta(days=30)).isoformat())
        return f"DGS10: {len(found['rows'])} observations" + (' (API key)' if config.credential('FRED_API_KEY') else ' (keyless CSV)')
    if key == 'sec_edgar':
        from quanterm.fundamentals.sec import SecClient
        found = SecClient().tickers()
        return f'{len(found):,} listed companies in the SEC ticker file'
    if key == 'unusual_whales':
        from quanterm.news.sources import unusual_whales_news
        return f"{len(unusual_whales_news('AAPL'))} recent headlines"
    if key == 'crypto_exchanges':
        import importlib.util
        if importlib.util.find_spec('ccxt') is None:
            raise RuntimeError('the ccxt package is not installed on the API server')
        return 'ccxt is installed; exchanges answer when a series is imported'
    return 'nothing to test'
