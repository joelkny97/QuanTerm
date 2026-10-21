"""Universe routes: the data model, identifier resolution, entity profiles with grouped relationships, supply chains,
relationship evidence, graph neighborhoods, builds and read-only Cypher."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from flask import Blueprint, Response, jsonify, request

from quanterm.core.instruments import validate_symbol
from quanterm.graph.store import EDGE_TYPES, GraphStore
from quanterm.universe import schema
from quanterm.universe.builder import GLOBAL_STEPS, STEPS
from quanterm.universe.ids import parse_query

from .jobs import JobCapacityError, make_jobs

GROUP_LIMIT = 60
NODE_FILTERS = set(schema.NODES) | {'company', 'manager', 'trust', 'private', 'person', 'fund', 'stock', 'etf', 'mutual_fund', 'index', 'crypto', 'macro',
                                    'industry', 'sector', 'document', 'article', 'social', 'event', 'options', 'book', 'strategy'}


def universe_routes(store: Any, graph: Optional[Callable[[], GraphStore]] = None, jobs: Any = None) -> Blueprint:
    api = Blueprint('universe', __name__)
    state = {'graph': None}
    queue = jobs if jobs is not None else make_jobs(store, 'universe_build')

    def current() -> GraphStore:
        if state['graph'] is None:
            state['graph'] = graph() if graph else GraphStore()
        return state['graph']

    @api.record_once
    def register(setup):
        setup.app.extensions.setdefault('lab_jobs', {})['universe_build'] = queue

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError):
        return jsonify(error=str(exc)), 400

    @api.errorhandler(JobCapacityError)
    def capacity(exc):
        response = jsonify(error=str(exc))
        response.headers['Retry-After'] = '2'
        return response, 503

    def names(arg: str, allowed) -> Optional[list]:
        raw = [part.strip() for part in request.args.get(arg, '').split(',') if part.strip()]
        unknown = set(raw) - set(allowed)
        if unknown:
            raise ValueError(f'unknown {arg}: {", ".join(sorted(unknown))}')
        return raw or None

    def integer(arg: str, default: int, low: int, high: int) -> int:
        try:
            return min(max(int(request.args.get(arg, default)), low), high)
        except ValueError:
            raise ValueError(f'{arg} must be an integer')

    def query_text() -> str:
        text = request.args.get('q', '').strip()
        if not 1 <= len(text) <= 120:
            raise ValueError('q must be 1 to 120 characters')
        return text

    def resolve(text: str) -> Optional[str]:
        """A uid, or any identifier that resolves to one (most specific scheme first)."""
        keys = [text] + parse_query(text) if ':' in text else parse_query(text)
        found = current().resolve(keys)
        return next((found[key] for key in keys if key in found), None)

    def missing(key: str):
        return jsonify(error=f'{key} is not in the universe yet; build it first'), 404

    @api.get('/v1/universe/schema')
    def model() -> Response:
        return jsonify(schema.describe())

    @api.get('/v1/universe/catalog')
    def catalog() -> Response:
        return jsonify(**schema.describe(), steps=list(STEPS), global_steps=list(GLOBAL_STEPS),
                       identifiers=['ticker', 'cik', 'cusip', 'isin', 'lei', 'series', 'class', 'ein', 'name'])

    @api.get('/v1/universe/stats')
    def stats() -> Response:
        return jsonify(current().stats())

    @api.post('/v1/universe/build')
    def build() -> Response:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            raise ValueError('send a JSON object')
        seeds = body.get('symbols') or []
        if not isinstance(seeds, list) or len(seeds) > 20:
            raise ValueError('symbols must be a list of at most 20 symbols')
        steps = body.get('steps') or list(STEPS)
        if not isinstance(steps, list) or set(steps) - set(STEPS):
            raise ValueError(f'steps must be some of: {", ".join(STEPS)}')
        return jsonify(queue.submit([], {'seeds': [validate_symbol(s) for s in seeds], 'steps': steps, 'refresh': bool(body.get('refresh'))})), 202

    @api.get('/v1/universe/jobs/<key>')
    def job(key: str) -> Response:
        found = queue.get(key, include_result=True)
        return (jsonify(found), 200) if found is not None else (jsonify(error='universe build job not found'), 404)

    @api.get('/v1/universe/resolve')
    def resolve_route() -> Response:
        text = query_text()
        uid = resolve(text)
        return jsonify(query=text, uid=uid, node=current().node(uid) if uid else None)

    @api.get('/v1/universe/search')
    def search() -> Response:
        text = query_text()
        limit = integer('limit', 20, 1, 50)
        exact = resolve(text)
        found = current().search(text, limit=limit) if len(text) >= 2 else []
        if exact:
            node = current().node(exact)
            found = ([node] if node else []) + [item for item in found if item['id'] != exact]
        return jsonify(results=found[:limit], exact=exact)

    @api.get('/v1/universe/entity/<path:key>')
    def entity(key: str) -> Response:
        """The entity, its identifiers and every relationship grouped by type and direction (strongest first), with sources."""
        uid = resolve(key)
        node = current().node(uid) if uid else None
        if node is None:
            return missing(key)
        edges = current().edges_of(uid)
        others = current().nodes([edge['dst'] if edge['src'] == uid else edge['src'] for edge in edges])
        groups: Dict[str, Dict[str, Any]] = {}
        for edge in edges:
            outgoing = edge['src'] == uid
            other = others.get(edge['dst'] if outgoing else edge['src'])
            if other is None:
                continue
            rel = schema.RELATIONS.get(edge['type'])
            direction = 'out' if outgoing or (rel and rel.symmetric) else 'in'
            group = groups.setdefault(f"{edge['type']}:{direction}", {
                'type': edge['type'], 'direction': direction, 'family': edge['family'], 'title': rel.titles[0 if direction == 'out' else 1] if rel else edge['type'],
                'count': 0, 'items': []})
            group['count'] += 1
            group['items'].append({'rid': edge['rid'], 'node': other, 'weight': edge['weight'], 'props': edge['props'], 'step': edge['step'], 'updated_at': edge['updated_at']})
        for group in groups.values():
            group['items'].sort(key=lambda item: -abs(item['weight'] if item['weight'] is not None else 0))
            group['items'] = group['items'][:GROUP_LIMIT]
        identifiers: Dict[str, List[str]] = {}
        for alias in current().aliases_of(uid):
            scheme, value = alias.split(':', 1)
            if scheme != 'name':
                identifiers.setdefault(scheme, []).append(value)
        return jsonify(node=node, uid=uid, identifiers=identifiers, relations=sorted(groups.values(), key=lambda group: -group['count']))

    @api.get('/v1/universe/supply-chain/<path:key>')
    def supply_chain(key: str) -> Response:
        """Suppliers (upstream tiers −1, −2…) and customers (downstream +1, +2…) of a company."""
        depth, per_node, direction = integer('depth', 2, 1, 3), integer('per_node', 25, 1, 100), request.args.get('direction', 'both')
        if direction not in ('up', 'down', 'both'):
            raise ValueError('direction must be up, down or both')
        uid = resolve(key)
        if uid is None:
            return missing(key)
        return jsonify(current().supply_chain(uid, direction=direction, depth=depth, per_node=per_node))

    @api.get('/v1/universe/relationship/<rid>')
    def relationship(rid: str) -> Response:
        """One relationship with both entities, its properties and the filings it was read from."""
        if not rid.isalnum() or len(rid) > 32:
            raise ValueError('rid must be a relationship id')
        found = current().relation(rid)
        return (jsonify(found), 200) if found else (jsonify(error='relationship not found'), 404)

    @api.get('/v1/universe/graph/<path:key>')
    def neighborhood(key: str) -> Response:
        depth, per_node = integer('depth', 1, 1, 3), integer('per_node', 15, 1, 100)
        uid = resolve(key)
        if uid is None:
            return missing(key)
        result = current().neighborhood(uid, depth=depth, types=names('types', EDGE_TYPES), node_types=names('node_types', NODE_FILTERS), per_node=per_node)
        return jsonify(node=current().node(uid), **result)

    @api.post('/v1/universe/query')
    def query() -> Response:
        body = request.get_json(silent=True) or {}
        cypher = body.get('cypher') if isinstance(body, dict) else None
        if not isinstance(cypher, str) or not 1 <= len(cypher) <= 2000:
            raise ValueError('cypher must be 1 to 2000 characters')
        params = body.get('params') or {}
        if not isinstance(params, dict):
            raise ValueError('params must be an object')
        try:
            rows = current().query(cypher, params, limit=500)
        except ValueError:
            raise
        except Exception as exc:  # syntax errors and the like come back from the engine
            return jsonify(error=f'query failed: {exc}'[:400]), 400
        return jsonify(rows=rows, count=len(rows))

    return api
