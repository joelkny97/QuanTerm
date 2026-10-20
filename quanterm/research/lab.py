"""Research lab requests: validate synchronously, run in a background job, return chart-ready results."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

import pandas as pd

from . import blocks as block_registry
from .diagnostics import _series, clean, correlation, diagnose
from .company import attach
from .context import point_in_time_panel
from .frame import closes, load_panel, parse_instruments
from .stats import TESTS, run_test

Progress = Callable[[float, str], None]
MAX_PANES = 6


def _dates(payload: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    start, end = payload.get('start'), payload.get('end')
    for value in (start, end):
        if value is not None:
            date.fromisoformat(value)
    if start and end and start > end:
        raise ValueError('start must be on or before end')
    return start, end


def validate_evaluate(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError('expected a JSON object')
    instruments = parse_instruments(payload.get('instruments'))
    start, end = _dates(payload)
    pipeline = block_registry.validate(payload.get('pipeline'), symbols={item['symbol'] for item in instruments})
    periods = payload.get('periods_per_year', 252)
    if type(periods) is not int or not 1 <= periods <= 100000:
        raise ValueError('periods_per_year must be a positive integer')
    return {'instruments': instruments, 'start': start, 'end': end, 'pipeline': pipeline, 'periods_per_year': periods}


def validate_stats(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError('expected a JSON object')
    instruments = parse_instruments(payload.get('instruments'))
    start, end = _dates(payload)
    test = payload.get('test')
    if test not in TESTS:
        raise ValueError(f'choose a test: {", ".join(TESTS)}')
    params = payload.get('params') or {}
    if not isinstance(params, dict):
        raise ValueError('params must be an object')
    return {'instruments': instruments, 'start': start, 'end': end, 'test': test, 'params': params}


def default_fetch(symbol: str, start: str, end: str) -> Dict[str, Any]:
    """Daily history of any length, via the shared history cache (end is clamped to today in the exchange's time zone)."""
    from quanterm.feeds.history import HistoryService
    return HistoryService().fetch(symbol, start, end)


def _saving(fetch: Callable, store: Any) -> Callable:
    """Persist fetched history as a dataset so results can be reproduced and sent to the backtest lab."""
    def run(symbol: str, start: str, end: str) -> Dict[str, Any]:
        dataset = fetch(symbol, start, end)
        if store is not None and not dataset.get('id') and dataset.get('rows'):
            dataset = {**dataset, 'id': store.save_dataset(dataset, source=dataset.get('source', 'yahoo_daily'), kind='history')}
        return dataset
    return run


def _labels(index: pd.DatetimeIndex) -> list[str]:
    return [stamp.strftime('%Y-%m-%d') for stamp in index]


def run_evaluate(request: Dict[str, Any], *, store: Any, fetch: Callable = default_fetch, progress: Progress = lambda *_: None) -> Dict[str, Any]:
    panel, sources = load_panel(request['instruments'], store=store, fetch=_saving(fetch, store), start=request['start'], end=request['end'], progress=progress)
    pipeline = request['pipeline']
    results = []
    for index, (symbol, frame) in enumerate(panel.items()):
        progress(0.5 + 0.4 * index / len(panel), f'evaluating {symbol}')
        # Other instruments are seen as of this instrument's close (no cross-exchange lookahead).
        seen = attach(point_in_time_panel(panel, symbol), symbol, pipeline, fetch=fetch)
        values = block_registry.evaluate(pipeline, frame, seen)
        overlays, panes, conditions = [], [], []
        for spec in pipeline['blocks']:
            block = block_registry.BLOCKS[spec['op']]
            item = {'id': spec['id'], 'label': f"{spec['id']} · {block.label}"}
            if block.output == 'bool':
                conditions.append({**item, 'true_bars': int(values[spec['id']].fillna(False).astype(bool).sum())})
            elif block.overlay and spec.get('input', 'close') in ('close', 'open', 'high', 'low'):
                overlays.append({**item, 'values': _series(values[spec['id']])})
            elif len(panes) < MAX_PANES:
                panes.append({**item, 'values': _series(values[spec['id']])})
        position = values['position']
        held = position.fillna(0)
        change = held.diff().fillna(held)
        score = values[pipeline['score']] if pipeline.get('score') else None
        results.append({
            'symbol': symbol, 'source': sources[symbol], 'timestamps': _labels(frame.index),
            'close': _series(frame['close']), 'overlays': overlays, 'panes': panes, 'conditions': conditions,
            'position': _series(position, 3), 'entries': [int(i) for i in (change > 0).to_numpy().nonzero()[0]], 'exits': [int(i) for i in (change < 0).to_numpy().nonzero()[0]],
            'diagnostics': diagnose(frame['close'], position, score, periods_per_year=request['periods_per_year']) if pipeline.get('signal') else None,
        })
    progress(0.95, 'summarizing')
    return {'kind': 'evaluate', 'as_of': datetime.now(timezone.utc).isoformat(), 'pipeline': pipeline, 'results': results,
            'correlation': correlation(closes(panel)) if len(panel) > 1 else None,
            'assumptions': ['Signals use completed daily bars; diagnostics apply positions from the next bar (close to close, no costs).',
                            'Other instruments are seen as of each instrument\'s own close: a later-closing market\'s same-day bar appears the next session.',
                            'Use the backtest lab for next-open fills, commissions and slippage.']}


def run_stats(request: Dict[str, Any], *, store: Any, fetch: Callable = default_fetch, progress: Progress = lambda *_: None) -> Dict[str, Any]:
    panel, sources = load_panel(request['instruments'], store=store, fetch=_saving(fetch, store), start=request['start'], end=request['end'], progress=progress)
    progress(0.6, f'running {request["test"]}')
    result = run_test(request['test'], panel, request['params'])
    return {'kind': 'stats', 'as_of': datetime.now(timezone.utc).isoformat(), 'sources': sources, **result}


def to_definition(pipeline: Dict[str, Any]) -> Dict[str, Any]:
    """Saved-strategy definition. Cross-instrument blocks read their other instruments point in time at backtest."""
    if not pipeline.get('signal'):
        raise ValueError('add a signal (entry condition) before saving a strategy')
    return {'kind': 'pipeline', 'blocks': pipeline['blocks'], 'signal': pipeline['signal'], **({'score': pipeline['score']} if pipeline.get('score') else {})}


def validate_custom(payload: Any) -> Dict[str, Any]:
    from quanterm.sdk import loader
    if not isinstance(payload, dict):
        raise ValueError('expected a JSON object')
    instruments = parse_instruments(payload.get('instruments'))
    start, end = _dates(payload)
    cls = loader.get(payload.get('key'))
    params = payload.get('params') or {}
    if not isinstance(params, dict):
        raise ValueError('params must be an object')
    cls.build_params(params)
    missing = [symbol for symbol in cls.universe if symbol not in {item['symbol'] for item in instruments}]
    if missing:
        raise ValueError(f'this strategy also reads {", ".join(missing)}; add it to the instruments')
    return {'instruments': instruments, 'start': start, 'end': end, 'key': payload['key'], 'params': params}


def run_custom(request: Dict[str, Any], *, store: Any, fetch: Callable = default_fetch, progress: Progress = lambda *_: None) -> Dict[str, Any]:
    """Run an SDK strategy on the primary instrument and score its weights like a rules pipeline."""
    from quanterm.sdk import Panel, loader
    panel_frames, sources = load_panel(request['instruments'], store=store, fetch=_saving(fetch, store), start=request['start'], end=request['end'], progress=progress)
    primary = request['instruments'][0]['symbol']
    cls = loader.get(request['key'])
    strategy = cls(cls.build_params(request['params']))
    panel = Panel(point_in_time_panel(panel_frames, primary), primary)
    progress(0.6, f'running {cls.name or cls.__name__}')
    strategy.fit(panel)
    weights = strategy.signals(panel)
    if not isinstance(weights, pd.Series):
        raise ValueError('signals must return a pandas Series')
    frame = panel_frames[primary]
    position = weights.reindex(frame.index).astype(float).clip(0, 1)
    held = position.fillna(0)
    change = held.diff().fillna(held)
    panes = [{'id': name, 'label': name, 'values': _series(pd.Series(values, dtype=float).reindex(frame.index))} for name, values in list(strategy.features(panel).items())[:MAX_PANES]]
    result = {'symbol': primary, 'source': sources[primary], 'timestamps': _labels(frame.index), 'close': _series(frame['close']), 'overlays': [], 'panes': panes, 'conditions': [],
              'position': _series(position, 3), 'entries': [int(i) for i in (change > 0).to_numpy().nonzero()[0]], 'exits': [int(i) for i in (change < 0).to_numpy().nonzero()[0]],
              'diagnostics': diagnose(frame['close'], position)}
    return {'kind': 'evaluate', 'as_of': datetime.now(timezone.utc).isoformat(), 'pipeline': None, 'custom': {'key': request['key'], 'name': cls.name or cls.__name__, 'params': request['params']},
            'results': [result], 'correlation': correlation(closes(panel_frames)) if len(panel_frames) > 1 else None,
            'assumptions': ['Weights come from your strategy module on completed daily bars; diagnostics apply them from the next bar (close to close, no costs).',
                            'Run the contract check before trusting results: it detects lookahead on synthetic data.']}
