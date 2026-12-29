"""Projections, forecasts and stress tests as background jobs.

Request types:
  projection – Monte Carlo of a saved backtest, paper backtest or ML model's out-of-sample returns
  forecast   – price forecast with intervals for one instrument
  simulation – Monte Carlo price paths (GBM and alternatives) from estimated drift and volatility
  replay     – historical crisis windows through a strategy
  shock      – instantaneous shocks to the paper portfolio
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict

from quanterm.storage.research import _now
from quanterm.auth.context import owner

from . import forecasts, projections, scenarios, simulations

TYPES = ('projection', 'forecast', 'simulation', 'replay', 'shock')
SOURCES = ('report', 'paper', 'model')


def validate(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict) or payload.get('type') not in TYPES:
        raise ValueError(f'type must be one of {", ".join(TYPES)}')
    kind = payload['type']
    if kind == 'projection':
        source = payload.get('source') or {}
        if source.get('kind') not in SOURCES or not isinstance(source.get('id'), str) or len(source['id']) != 32:
            raise ValueError('choose a saved backtest, paper backtest or ML model to project')
        return {'type': kind, 'source': {'kind': source['kind'], 'id': source['id']}, 'settings': projections.validate(payload.get('settings') or {})}
    if kind in ('forecast', 'simulation'):
        from quanterm.research.frame import parse_instruments
        instrument = parse_instruments([payload.get('instrument')])[0]
        settings = (forecasts if kind == 'forecast' else simulations).validate(payload.get('settings') or {})
        return {'type': kind, 'instrument': instrument, 'start': payload.get('start'), 'end': payload.get('end'), 'settings': settings}
    if kind == 'replay':
        return {'type': kind, **scenarios.validate_replay(payload)}
    return {'type': kind, 'settings': scenarios.validate_shock(payload.get('settings') or {})}


def _source_returns(source: Dict[str, str], store: Any):
    if source['kind'] == 'report':
        report = store.run(source['id'])
        if report is None:
            raise ValueError('backtest report not found')
        return projections.returns_from_equity(report['curves']['equity']), f"{report['manifest']['config']['symbol']} · {report['manifest']['config']['strategy']}", report['manifest']['config'].get('periods_per_year', 252)
    if source['kind'] == 'paper':
        from quanterm.storage.multi import MultiBookStore
        report = MultiBookStore(store).report(source['id'])
        return projections.returns_from_equity(report['curves']['equity']), f"paper · {report['manifest']['strategy']}", 252
    from quanterm.ml.registry import ModelStore
    record = ModelStore(store).get(source['id'])
    return projections.returns_from_equity(record['diagnostics']['curves']['equity']), f"model · {record['name']}", 252


def run(request: Dict[str, Any], *, store: Any, fetch: Callable | None = None, progress: Callable[[float, str], None] = lambda *_: None,
        config_builder: Callable | None = None) -> Dict[str, Any]:
    from quanterm.research.lab import _saving, default_fetch
    kind = request['type']
    freshness: Dict[str, Any] = {}
    if fetch is None and kind in ('forecast', 'simulation'):
        # Price models run on current data: stale or lagging history is fetched again with the cache bypassed.
        from quanterm.feeds.freshness import fetch_fresh, history_refetch

        def fetch(symbol: str, start: str, end: str) -> Dict[str, Any]:
            dataset = fetch_fresh(default_fetch, history_refetch, symbol, start, end)
            freshness[symbol] = dataset.pop('freshness')
            return dataset
    fetch = fetch or default_fetch
    if kind == 'projection':
        progress(0.2, 'loading returns')
        returns, subject, periods = _source_returns(request['source'], store)
        progress(0.4, 'simulating')
        result = {'subject': subject, **projections.project(returns, request['settings'], periods_per_year=periods)}
    elif kind in ('forecast', 'simulation'):
        from quanterm.research.frame import load_panel
        panel, sources = load_panel([request['instrument']], store=store, fetch=_saving(fetch, store), start=request['start'], end=request['end'], progress=progress)
        symbol = request['instrument']['symbol']
        model = forecasts.forecast if kind == 'forecast' else simulations.run
        source = {**sources[symbol], **({'freshness': freshness[symbol]} if symbol in freshness else {})}
        result = {'subject': symbol, 'source': source, **model(panel[symbol]['close'], request['settings'], progress)}
    elif kind == 'replay':
        builder = config_builder or _default_config
        result = {'subject': request['symbol'], **scenarios.replay(request, config_builder=builder, fetch=fetch, progress=progress)}
    else:
        from quanterm.portfolio.summary import summarize
        from quanterm.storage.multi import MultiBookStore
        summary = summarize(MultiBookStore(store).all(), store.latest_market_quote)
        betas = None
        if request['settings']['mode'] == 'beta':
            progress(0.3, 'estimating betas')
            symbols = sorted({p['symbol'] for p in summary['positions'] if p['kind'] in ('stock', 'etf', 'crypto')})
            betas = scenarios.estimate_betas(symbols, request['settings']['benchmark'], fetch)
        result = {'subject': 'paper portfolio', **scenarios.portfolio_shock(summary, request['settings'], betas=betas)}
    return {'type': kind, 'created_at': _now(), **result}


def _default_config(config: Dict[str, Any], symbol: str):
    from quanterm.research import ResearchConfig
    allowed = {key: value for key, value in config.items() if key in ResearchConfig.__dataclass_fields__ and key != 'symbol'}
    return ResearchConfig(symbol=symbol, **allowed)


def headline(result: Dict[str, Any]) -> Dict[str, Any]:
    """Compact summary for listings."""
    kind = result['type']
    if kind == 'projection':
        return {'median': result['final']['median'], 'p_loss': result['final']['p_loss'], 'var95': result['final']['var95'], 'horizon': result['horizon']}
    if kind == 'simulation':
        return {'median': result['terminal']['median'], 'p_up': result['terminal']['p_up'], 'horizon': result['horizon'], 'model': result['model']}
    if kind == 'forecast':
        return {'expected_return': result['expected_return'], 'horizon': result['horizon'], 'model': result['model'],
                'relative_mae': (result.get('accuracy') or {}).get('relative_mae')}
    if kind == 'replay':
        available = [e for e in result['episodes'] if e.get('available')]
        return {'episodes': len(available), 'worst': min((e['strategy_return'] for e in available), default=None)}
    return {'total_pnl': result['total_pnl'], 'equity_change': result['equity_change']}


class ForecastIndex:
    """Listing of completed forecast jobs; full documents live in research_results."""

    def __init__(self, store) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS forecast_runs (id TEXT PRIMARY KEY, type TEXT NOT NULL, subject TEXT NOT NULL, created_at TEXT NOT NULL, headline TEXT NOT NULL)')
            from quanterm.auth import ownership
            ownership.ensure(store, db, 'forecast_runs')

    def add(self, key: str, result: Dict[str, Any]) -> None:
        with self.store.connect() as db:
            db.execute('INSERT INTO forecast_runs (id, type, subject, created_at, headline, owner_id) VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING', (key, result['type'], str(result.get('subject', ''))[:120], result['created_at'], json.dumps(headline(result)), owner()))

    def list(self, limit: int = 100) -> list[Dict[str, Any]]:
        with self.store.connect() as db:
            rows = [dict(row) for row in db.execute('SELECT id,type,subject,created_at,headline FROM forecast_runs WHERE owner_id=? ORDER BY created_at DESC LIMIT ?', (owner(), limit))]
        for row in rows:
            row['headline'] = json.loads(row['headline'])
        return rows

    def delete(self, key: str) -> None:
        with self.store.connect() as db:
            db.execute('DELETE FROM forecast_runs WHERE id=? AND owner_id=?', (key, owner()))
