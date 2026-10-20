"""Relationship graph routes: build jobs, ego graphs around a node, search, stats and read-only Cypher."""
from __future__ import annotations

from typing import Any, Callable, Optional

from flask import Blueprint, Response, jsonify, request

from quanterm.core.instruments import validate_symbol
from quanterm.graph.builder import STEPS, sid
from quanterm.graph.store import EDGE_TYPES, NODE_TYPES, GraphStore

from .jobs import JobCapacityError, make_jobs


def graph_routes(store: Any, graph: Optional[Callable[[], GraphStore]] = None, jobs: Any = None) -> Blueprint:
    api = Blueprint('graph', __name__)
    state = {'graph': None}
    queue = jobs if jobs is not None else make_jobs(store, 'graph_build')

    def current() -> GraphStore:
        if state['graph'] is None:
            state['graph'] = graph() if graph else GraphStore()
        return state['graph']

    @api.record_once
    def register(setup):
        setup.app.extensions.setdefault('lab_jobs', {})['graph_build'] = queue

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

    @api.get('/v1/graph/catalog')
    def catalog() -> Response:
        return jsonify(node_types=list(NODE_TYPES), edge_types=list(EDGE_TYPES), steps=list(STEPS))

    @api.get('/v1/graph/stats')
    def stats() -> Response:
        return jsonify(current().stats())

    @api.post('/v1/graph/build')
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
        return jsonify(queue.submit([], {'seeds': [validate_symbol(s) for s in seeds], 'steps': steps})), 202

    @api.get('/v1/graph/jobs/<key>')
    def job(key: str) -> Response:
        found = queue.get(key, include_result=True)
        return (jsonify(found), 200) if found is not None else (jsonify(error='graph build job not found'), 404)

    @api.get('/v1/graph/search')
    def search() -> Response:
        text = request.args.get('q', '').strip()
        if not 1 <= len(text) <= 80:
            raise ValueError('q must be 1 to 80 characters')
        return jsonify(results=current().search(text, limit=min(int(request.args.get('limit', 20)), 100)))

    @api.get('/v1/graph/node/<path:key>')
    def node(key: str) -> Response:
        return neighborhood(key)

    @api.get('/v1/graph/<symbol>')
    def symbol_graph(symbol: str) -> Response:
        return neighborhood(sid(validate_symbol(symbol)))

    def neighborhood(key: str) -> Response:
        try:
            depth = min(max(int(request.args.get('depth', 1)), 1), 3)
            per_node = min(max(int(request.args.get('per_node', 25)), 1), 100)
        except ValueError:
            raise ValueError('depth and per_node must be integers')
        found = current().node(key)
        result = current().neighborhood(key, depth=depth, types=names('types', EDGE_TYPES), node_types=names('node_types', NODE_TYPES), per_node=per_node)
        return jsonify(node=found, **result)

    @api.post('/v1/graph/query')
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
