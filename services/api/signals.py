"""Armed strategies and their live signals."""
from __future__ import annotations

import os
from typing import Any, Optional

from flask import Blueprint, Response, jsonify, request

from quanterm.live.signals import LiveSignals


def signal_routes(store: Any, history: Any, live: Optional[LiveSignals] = None) -> Blueprint:
    api = Blueprint('signals', __name__)
    state: dict = {'live': live}

    def service() -> LiveSignals:
        if state['live'] is None:
            from quanterm.tasks.events import EventPublisher
            publisher = EventPublisher(os.environ.get('QUANTERM_BROKER_URL'))
            state['live'] = LiveSignals(store, history=history, publish=publisher.publish)
        return state['live']

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError) -> tuple[Response, int]:
        return jsonify(error=str(exc)), 400

    @api.get('/v1/signals/armed')
    def armed() -> Response:
        live = service()
        return jsonify(armed=[live.describe(record) for record in live.signals.list()])

    @api.post('/v1/signals/armed')
    def arm() -> tuple[Response, int]:
        return jsonify(service().arm(request.get_json(silent=True))), 201

    @api.patch('/v1/signals/armed/<key>')
    def update(key: str) -> Response:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) - {'status'}:
            raise ValueError('only status (active or paused) can be changed')
        return jsonify(service().set_status(key, payload.get('status')))

    @api.delete('/v1/signals/armed/<key>')
    def disarm(key: str) -> Response:
        service().signals.get(key)
        service().signals.delete(key)
        return jsonify(deleted=key)

    @api.post('/v1/signals/armed/<key>/run')
    def run_now(key: str) -> Response:
        live = service()
        try:
            created = live.run(key)
        except ValueError:
            raise
        except Exception as exc:  # provider or data failures are recorded on the strategy
            return jsonify(error=f'evaluation failed: {exc}', armed=live.describe(live.signals.get(key))), 502
        return jsonify(created=created, armed=live.describe(live.signals.get(key)))

    @api.get('/v1/signals')
    def history_feed() -> Response:
        return jsonify(signals=service().signals.signals(armed_id=request.args.get('armed_id'), symbol=(request.args.get('symbol') or '').upper() or None,
                                                         limit=int(request.args.get('limit', 100))))

    return api
