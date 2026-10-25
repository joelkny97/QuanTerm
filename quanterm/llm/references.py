"""References to saved work for the assistant: backtest runs, research sessions, research results, ML models and forecasts.

Every saved item already has a 32-character hex id. A reference is ``<kind>:<id>`` (``run:``, ``session:``, ``result:``,
``model:``, ``forecast:``) or the bare id, which is looked up in each store. ``resolve`` turns one into a compact,
factual summary small enough for a model's context: headline metrics, the benchmark, yearly returns, the worst drawdown,
costs and exposure, rather than thousands of bars.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
from quanterm.auth.context import owner

KINDS = ('run', 'session', 'result', 'model', 'forecast')
PATTERN = re.compile(r'(?<![A-Za-z0-9])(?:(run|session|result|model|forecast)[:#])?([a-f0-9]{32})(?![A-Za-z0-9])')


def _num(value: Any, digits: int = 4) -> Optional[float]:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, digits) if math.isfinite(value) else None


def _round(value: Any, budget: int = 12) -> Any:
    """Rounds numbers and trims long lists so a summary stays small."""
    if isinstance(value, float):
        return _num(value)
    if isinstance(value, dict):
        return {key: _round(item, budget) for key, item in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        items = [_round(item, budget) for item in list(value)[:budget]]
        return items + [f'… {len(value) - budget} more'] if len(value) > budget else items
    return value


def find(text: str) -> List[Dict[str, Optional[str]]]:
    """References written in a message: [{'kind': 'run' | None, 'id': '…'}], in order, without duplicates."""
    seen, out = set(), []
    for kind, key in PATTERN.findall(text or ''):
        if key not in seen:
            seen.add(key)
            out.append({'kind': kind or None, 'id': key})
    return out


def _curve_stats(timestamps: Sequence[str], equity: Sequence[float], benchmark: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    index = pd.DatetimeIndex(pd.to_datetime(list(timestamps), utc=True)).tz_convert(None)
    curve = pd.Series(np.asarray(equity, dtype=float), index=index).dropna()
    if len(curve) < 2:
        return {}
    yearly = curve.groupby(curve.index.year).last()
    starts = curve.groupby(curve.index.year).first()
    prior = yearly.shift(1).fillna(starts)
    out: Dict[str, Any] = {'start': curve.index[0].strftime('%Y-%m-%d'), 'end': curve.index[-1].strftime('%Y-%m-%d'),
                           'yearly_returns': {str(year): _num(value) for year, value in (yearly / prior - 1).items()}}
    if benchmark is not None and len(benchmark) == len(equity):
        bench = pd.Series(np.asarray(benchmark, dtype=float), index=index).dropna()
        byear, bstart = bench.groupby(bench.index.year).last(), bench.groupby(bench.index.year).first()
        out['benchmark_yearly_returns'] = {str(year): _num(value) for year, value in (byear / byear.shift(1).fillna(bstart) - 1).items()}
    peak = curve.cummax()
    drawdown = curve / peak - 1
    trough = drawdown.idxmin()
    top = curve[:trough].idxmax()
    recovered = curve[trough:][curve[trough:] >= curve[top]]
    out['worst_drawdown'] = {'depth': _num(drawdown.min()), 'peak': top.strftime('%Y-%m-%d'), 'trough': trough.strftime('%Y-%m-%d'),
                             'recovered': recovered.index[0].strftime('%Y-%m-%d') if len(recovered) else None}
    monthly = curve.resample('ME').last().pct_change().dropna()
    if len(monthly):
        out['best_month'] = {'month': monthly.idxmax().strftime('%Y-%m'), 'return': _num(monthly.max())}
        out['worst_month'] = {'month': monthly.idxmin().strftime('%Y-%m'), 'return': _num(monthly.min())}
    return out


def _run(store: Any, key: str) -> Dict[str, Any]:
    report = store.run(key)
    if report is None:
        raise KeyError(key)
    config = report['manifest']['config']
    curves = report.get('curves') or {}
    definition = config.get('strategy_definition') or report['manifest'].get('strategy_definition')
    exposure = {k: v for k, v in (report.get('exposure') or {}).items() if k != 'net_series'}
    signal = report.get('signal_analysis') or {}
    fills = report.get('fills') or []
    return {
        'kind': 'run', 'id': key, 'title': f"Backtest {config['symbol']} · {config['strategy']}",
        'symbol': config['symbol'],
        'strategy': {'name': config['strategy'], 'definition': _round(definition), 'allow_short': config.get('allow_short'), 'max_weight': config.get('max_weight')},
        'costs': {'commission_bps': config.get('commission_bps'), 'slippage_bps': config.get('slippage_bps'), 'borrow_bps': config.get('borrow_bps'), 'initial_cash': config.get('initial_cash')},
        'data': {'bars': report['manifest'].get('bar_count'), 'adjustment': config.get('adjustment'), 'source': _round(report['manifest'].get('source'))},
        'metrics': _round(report.get('metrics')), 'benchmark_metrics': _round(report.get('benchmark_metrics')),
        'performance': _curve_stats(curves.get('timestamps') or [], curves.get('equity') or [], curves.get('benchmark_equity')) if curves.get('equity') else {},
        'trading': {'fills': len(fills), 'signals': len(report.get('signals') or []), 'pending_signal': _round(report.get('pending_signal'))},
        'exposure': _round(exposure), 'signal_analysis': _round(signal.get('summary') or signal, 6),
        'assumptions': _round(report['manifest'].get('assumptions'), 6),
    }


def _model(store: Any, key: str) -> Dict[str, Any]:
    from quanterm.ml.registry import ModelStore
    record = ModelStore(store).get(key)
    diagnostics = record.get('diagnostics') or {}
    return {
        'kind': 'model', 'id': key, 'title': f"Model {record['name']}", 'symbol': record.get('symbol'), 'task': record.get('task'),
        'model': _round(record.get('model')), 'label': record.get('label'), 'features': record.get('features'), 'threshold': record.get('threshold'),
        'training': {'start': record.get('train_start'), 'end': record.get('train_end'), 'rows': record.get('rows'), 'validation': record.get('validation')},
        'cross_validation': {'summary': _round(record.get('summary')), 'folds': _round(record.get('folds'), 8)},
        'importance': _round(record.get('importance'), 8),
        'out_of_sample_signal': _round({k: v for k, v in diagnostics.items() if k not in ('curves',)}, 8),
        'confusion': record.get('confusion'), 'trained_on': record.get('trained_on'),
    }


def _result(store: Any, key: str) -> Dict[str, Any]:
    from quanterm.storage.results import ResultStore
    body = ResultStore(store).get(key)
    if body is None:
        raise KeyError(key)
    kind = body.get('kind') or body.get('type')
    if kind == 'ml':
        return _model(store, body['model_id'])
    out: Dict[str, Any] = {'kind': 'result', 'id': key, 'result_kind': kind}
    if kind == 'stats':
        out.update(title=f"Statistics · {body.get('test')}", test=body.get('test'),
                   findings=_round({k: v for k, v in body.items() if k not in ('kind', 'as_of', 'sources', 'series', 'residuals', 'timestamps')}, 10))
    elif kind == 'evaluate':
        out.update(title='Signal evaluation', pipeline=_round(body.get('pipeline')),
                   results=[{'symbol': item.get('symbol'), 'diagnostics': _round({k: v for k, v in (item.get('diagnostics') or {}).items() if k != 'curves'}, 8),
                             'entries': len(item.get('entries') or []), 'exits': len(item.get('exits') or [])} for item in body.get('results') or []][:6],
                   assumptions=body.get('assumptions'))
    elif kind == 'portfolio':
        curves = body.get('curves') or {}
        out.update(title=f"Portfolio · {(body.get('manifest') or {}).get('strategy_label')}", metrics=_round(body.get('metrics')), benchmark_metrics=_round(body.get('benchmark_metrics')),
                   performance=_curve_stats(curves.get('timestamps') or [], curves.get('equity') or [], curves.get('benchmark_equity')) if curves.get('equity') else {},
                   contributions=_round(body.get('contributions'), 10), latest_weights=_round(body.get('latest_weights')), fills=body.get('fill_count'),
                   request=_round((body.get('manifest') or {}).get('request')))
    elif kind == 'forecast':
        out.update(title=f"Forecast · {body.get('subject')} · {body.get('label')}", kind='forecast', subject=body.get('subject'), horizon=body.get('horizon'),
                   last_close=_num(body.get('last_close')), expected_return=_num(body.get('expected_return')),
                   accuracy=_round({k: v for k, v in (body.get('accuracy') or {}).items() if k != 'rows'}),
                   final=_round({key: (body.get('forecast') or {}).get(key, [None])[-1] for key in ('median', 'lo80', 'hi80', 'lo95', 'hi95')}),
                   assumptions=body.get('assumptions'))
    else:
        out.update(title=f'Result · {kind}', body=_round(body, 8))
    return out


def _session(store: Any, key: str, *, replay: bool = True, fetch: Any = None) -> Dict[str, Any]:
    """A saved research session's setup, and, for rules and statistics sessions, its results recomputed with current data."""
    from quanterm.storage.results import SessionStore
    session = SessionStore(store).get(key)
    state = session['state']
    out: Dict[str, Any] = {'kind': 'session', 'id': key, 'title': f"Research session {session['name']}", 'mode': session['mode'], 'updated_at': session['updated_at'],
                           'setup': _round({k: v for k, v in state.items() if k in ('instruments', 'start', 'end', 'pipeline', 'test', 'params')}),
                           'symbol': ((state.get('instruments') or [{}])[0] or {}).get('symbol')}
    if not replay:
        return out
    try:
        from quanterm.research import lab
        kwargs = {'store': store, **({'fetch': fetch} if fetch else {})}
        if session['mode'] == 'stats' and state.get('test'):
            result = lab.run_stats(lab.validate_stats({k: state.get(k) for k in ('instruments', 'start', 'end', 'test', 'params')}), **kwargs)
            out['replayed'] = {'test': result.get('test'), 'findings': _round({k: v for k, v in result.items() if k not in ('kind', 'as_of', 'sources', 'series', 'residuals', 'timestamps')}, 10)}
        elif session['mode'] == 'rules' and state.get('pipeline'):
            result = lab.run_evaluate(lab.validate_evaluate({k: state.get(k) for k in ('instruments', 'start', 'end', 'pipeline')}), **kwargs)
            out['replayed'] = {'signal_diagnostics': [{'symbol': item['symbol'], 'diagnostics': _round({k: v for k, v in (item.get('diagnostics') or {}).items() if k != 'curves'}, 8),
                                                       'entries': len(item['entries']), 'exits': len(item['exits'])} for item in result['results']][:6]}
        if 'replayed' in out:
            out['replayed']['note'] = 'recomputed now from the saved setup with current data'
    except Exception as exc:  # the setup alone is still useful context
        out['replay_error'] = str(exc)[:300]
    return out


def resolve(store: Any, key: str, kind: Optional[str] = None, *, replay: bool = True, fetch: Any = None) -> Dict[str, Any]:
    """The summary of one saved item; ``kind`` None tries each store. Raises KeyError when nothing has that id."""
    if not re.fullmatch(r'[a-f0-9]{32}', key or ''):
        raise ValueError('references are 32-character hex ids')
    order = [kind] if kind else ['run', 'session', 'model', 'result']
    for name in order:
        try:
            if name == 'run':
                return _run(store, key)
            if name == 'session':
                return _session(store, key, replay=replay, fetch=fetch)
            if name == 'model':
                return _model(store, key)
            if name in ('result', 'forecast'):
                return _result(store, key)
        except KeyError:
            continue
    raise KeyError(key)


def catalog(store: Any, query: str = '', limit: int = 40) -> List[Dict[str, Any]]:
    """Recent saved items to pick from, newest first: {ref, kind, id, title, symbol, created_at}."""
    from quanterm.ml.registry import ModelStore
    from quanterm.storage.results import ResultStore, SessionStore
    ResultStore(store)  # creates research_results on a fresh database
    items: List[Dict[str, Any]] = []
    for run in store.runs():
        metrics = run.get('metrics') or {}
        items.append({'kind': 'run', 'id': run['id'], 'title': f"Backtest {run['symbol']} · {run['strategy']}", 'symbol': run['symbol'], 'created_at': run['created_at'],
                      'detail': f"return {metrics.get('total_return', 0) * 100:.1f}%, Sharpe {metrics.get('sharpe') or 0:.2f}" if metrics else ''})
    for session in SessionStore(store).list():
        items.append({'kind': 'session', 'id': session['id'], 'title': f"Research session {session['name']}", 'symbol': None, 'created_at': session['updated_at'], 'detail': session['mode']})
    for model in ModelStore(store).list():
        items.append({'kind': 'model', 'id': model['id'], 'title': f"Model {model['name']}", 'symbol': model['symbol'], 'created_at': model['created_at'], 'detail': model['task']})
    with store.connect() as db:
        rows = db.execute("SELECT id, kind, created_at, body FROM research_results WHERE owner_id=? AND kind IN ('research_stats','research_eval','research_custom','portfolio','forecast') "
                          'ORDER BY created_at DESC LIMIT 100', (owner(),)).fetchall()
    labels = {'research_stats': 'Statistics result', 'research_eval': 'Signal evaluation', 'research_custom': 'Custom strategy evaluation', 'portfolio': 'Portfolio backtest', 'forecast': 'Forecast'}
    from quanterm.storage.research import _unpack
    for row in rows:
        try:
            body = _unpack(row['body'])
        except Exception:
            body = {}
        subject = body.get('subject') or body.get('target') or next(iter(body.get('sources') or {}), None) or next((item.get('symbol') for item in body.get('results') or []), None)
        detail = body.get('test') or (body.get('manifest') or {}).get('strategy_label') or body.get('label') or ''
        items.append({'kind': 'forecast' if row['kind'] == 'forecast' else 'result', 'id': row['id'], 'title': labels[row['kind']] + (f' · {subject}' if subject else ''),
                      'symbol': subject, 'created_at': row['created_at'], 'detail': str(detail)[:80]})
    words = (query or '').lower().split()
    found = [item for item in items if all(word in f"{item['title']} {item['symbol'] or ''} {item['id']} {item['detail']}".lower() for word in words)]
    found.sort(key=lambda item: item['created_at'] or '', reverse=True)
    return [{**item, 'ref': f"{item['kind']}:{item['id']}"} for item in found[:limit]]
