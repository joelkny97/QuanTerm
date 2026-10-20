"""Fundamentals and corporate-events routes over the core feeds."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Optional

import pandas as pd
from flask import Blueprint, Response, jsonify, request

from quanterm.core.instruments import validate_symbol
from quanterm.events import EVENT_TYPES, EventsService, event_study
from quanterm.feeds.adjustments import adjust, session_of
from quanterm.fundamentals import METRICS, RATIOS, FundamentalsService, SecConfigError, SecUnavailable


def _number(value: Any) -> Optional[float]:
    return None if value is None or pd.isna(value) else round(float(value), 6)


def fundamentals_routes(history: Any, fundamentals: Optional[FundamentalsService] = None, events: Optional[EventsService] = None, store: Any = None) -> Blueprint:
    api = Blueprint('fundamentals', __name__)
    state: Dict[str, Any] = {'fundamentals': fundamentals, 'events': events}

    def feeds() -> tuple[FundamentalsService, EventsService]:
        # Built lazily so the API starts without SEC configuration.
        if state['fundamentals'] is None:
            state['fundamentals'] = FundamentalsService()
        if state['events'] is None:
            state['events'] = EventsService(state['fundamentals'].sec, fundamentals=state['fundamentals'], history=history)
        return state['fundamentals'], state['events']

    @api.errorhandler(SecConfigError)
    def not_configured(exc: SecConfigError) -> tuple[Response, int]:
        return jsonify(error=str(exc), configure='QUANTERM_SEC_USER_AGENT'), 503

    @api.errorhandler(SecUnavailable)
    def unavailable(exc: SecUnavailable) -> tuple[Response, int]:
        return jsonify(error=str(exc)), 502

    @api.errorhandler(ValueError)
    def invalid(exc: ValueError) -> tuple[Response, int]:
        return jsonify(error=str(exc)), 400

    def closes(symbol: str, start: str, end: str) -> tuple[pd.Series, list]:
        rows = history.fetch(symbol, start, end)['rows']
        adjusted = adjust(rows, 'total_return')
        index = pd.DatetimeIndex([pd.Timestamp(session_of(row), tz='UTC') for row in adjusted])
        return pd.Series([row['close'] for row in adjusted], index=index), rows

    @api.get('/v1/fundamentals/catalog')
    def catalog() -> Response:
        return jsonify(metrics=[{'key': m.key, 'label': m.label, 'unit': m.unit, 'kind': m.kind, 'statement': m.statement} for m in METRICS.values()],
                       ratios=[{'key': key, 'label': label} for key, label in RATIOS.items()], event_types=EVENT_TYPES)

    @api.get('/v1/fundamentals/<symbol>')
    def statements(symbol: str) -> Response:
        service, _ = feeds()
        period = request.args.get('period', 'Q')
        return jsonify(service.statements(validate_symbol(symbol), period=period, limit=int(request.args.get('limit', 12)), source=request.args.get('source', 'auto')))

    @api.get('/v1/fundamentals/<symbol>/daily')
    def daily(symbol: str) -> Response:
        """Point-in-time fundamentals and valuation ratios on each trading session."""
        service, _ = feeds()
        symbol = validate_symbol(symbol)
        end = request.args.get('end', date.today().isoformat())
        start = request.args.get('start', (date.fromisoformat(end) - timedelta(days=5 * 365)).isoformat())
        close, rows = closes(symbol, start, end)
        frame = service.daily(symbol, close.index, price_rows=rows, source=request.args.get('source', 'auto'))
        columns = [column for column in (request.args.get('columns') or '').split(',') if column] or list(frame.columns)
        missing = [column for column in columns if column not in frame]
        if missing:
            raise ValueError(f'unknown columns: {", ".join(missing)}')
        return jsonify(symbol=symbol, source=frame.attrs.get('source'), name=frame.attrs.get('name'), currency_mismatch=frame.attrs.get('currency_mismatch', False),
                       dates=[stamp.date().isoformat() for stamp in frame.index], close=[_number(v) for v in close],
                       series={column: [_number(v) for v in frame[column]] for column in columns}, ratios=RATIOS)

    @api.get('/v1/options/<symbol>/metrics')
    def options_metrics(symbol: str) -> Response:
        """Latest options metrics (captured now if the newest capture is older than 15 minutes) and the capture history."""
        from quanterm.options.service import ALL_METRICS, OptionsMetricsService
        service = OptionsMetricsService(store)
        symbol = validate_symbol(symbol)
        try:
            limit = int(request.args.get('limit', 500))
        except ValueError as exc:
            raise ValueError('limit must be a whole number') from exc
        try:
            latest = service.latest(symbol)
        except ValueError:
            raise
        except Exception as exc:
            raise SecUnavailable(f'option chain for {symbol} is unavailable: {exc}') from exc
        return jsonify(symbol=symbol, latest=latest, history=service.records(symbol, limit=limit),
                       metrics=[{'key': key, 'label': label} for key, label in ALL_METRICS.items()],
                       note='History accumulates from daily captures after each close; each value counts from its capture time.')

    @api.get('/v1/events/<symbol>')
    def company_events(symbol: str) -> Response:
        _, service = feeds()
        end = request.args.get('end', date.today().isoformat())
        start = request.args.get('start', (date.fromisoformat(end) - timedelta(days=3 * 365)).isoformat())
        types = [kind for kind in (request.args.get('types') or '').split(',') if kind] or None
        return jsonify(service.events(validate_symbol(symbol), start, end, types=types))

    @api.post('/v1/events/study')
    def study() -> Response:
        """Average returns around a company's events, optionally versus a benchmark, split by earnings surprise when known."""
        _, service = feeds()
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ValueError('expected a JSON object')
        symbol = validate_symbol(payload.get('symbol'))
        kind = payload.get('type', 'earnings')
        if kind not in EVENT_TYPES:
            raise ValueError(f'type must be one of {", ".join(EVENT_TYPES)}')
        window = payload.get('window', [-5, 20])
        if not isinstance(window, list) or len(window) != 2 or not all(type(value) is int for value in window):
            raise ValueError('window must be [before, after] in sessions, e.g. [-5, 20]')
        end = payload.get('end', date.today().isoformat())
        start = payload.get('start', (date.fromisoformat(end) - timedelta(days=10 * 365)).isoformat())
        found = service.events(symbol, start, end, types=[kind])['events']
        margin = timedelta(days=int(window[1] * 1.6) + 10)
        span = ((date.fromisoformat(start) - timedelta(days=int(-window[0] * 1.6) + 10)).isoformat(), min(date.today(), date.fromisoformat(end) + margin).isoformat())
        close, _ = closes(symbol, *span)
        benchmark = None
        if payload.get('benchmark'):
            benchmark, _ = closes(validate_symbol(payload['benchmark']), *span)
        sessions = [event['session'] for event in found]
        result = {'symbol': symbol, 'type': kind, 'benchmark': payload.get('benchmark'), 'all': event_study(close, sessions, benchmark=benchmark, window=tuple(window))}
        if any(event.get('surprise') is not None for event in found):
            for name, keep in (('beat', lambda value: value > 0), ('miss', lambda value: value < 0)):
                chosen = [event['session'] for event in found if event.get('surprise') is not None and keep(event['surprise'])]
                result[name] = event_study(close, chosen, benchmark=benchmark, window=tuple(window))
        return jsonify(result)

    return api
