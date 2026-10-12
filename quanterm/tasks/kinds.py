"""Background job kinds: how each job's input is encoded, executed, saved and loaded.

Everything here is framework independent; Celery workers and the API both use it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, Optional, Sequence

Progress = Callable[[float, str], None]


@dataclass(frozen=True)
class JobKind:
    name: str
    queue: str
    encode: Callable[[Sequence[Dict[str, Any]], Any], Dict[str, Any]]
    describe: Callable[[Any], Dict[str, str]]
    run: Callable[[Dict[str, Any], Progress, Any], Dict[str, Any]]
    complete: Callable[[Any, str, Dict[str, Any]], None]
    load: Callable[[Any, str], Optional[Dict[str, Any]]]


def _research_run(params: Dict[str, Any], progress: Progress, store: Any = None) -> Dict[str, Any]:
    from quanterm.research import ResearchConfig, research_backtest
    progress(0.1, 'simulating')
    return research_backtest(params['rows'], ResearchConfig(**params['config']), source='api_inline_rows')


def _paper_run(params: Dict[str, Any], progress: Progress, store: Any = None) -> Dict[str, Any]:
    from quanterm.research.paper import PaperConfig, paper_backtest
    progress(0.1, 'simulating')
    rows = {item['instrument_id']: item['rows'] for item in params['rows']}
    return paper_backtest(params['book'], rows, PaperConfig(**params['config']))


def _paper_store(store):
    from quanterm.storage.multi import MultiBookStore
    return MultiBookStore(store)


def _paper_load(store, key: str) -> Optional[Dict[str, Any]]:
    try:
        return _paper_store(store).report(key)
    except KeyError:
        return None


RESEARCH = JobKind(
    name='research', queue='backtest',
    encode=lambda rows, config: {'rows': list(rows), 'config': asdict(config)},
    describe=lambda config: {'symbol': config.symbol, 'strategy': config.strategy},
    run=_research_run,
    complete=lambda store, key, result: store.save_run(key, result),
    load=lambda store, key: store.run(key),
)

PAPER = JobKind(
    name='paper', queue='backtest',
    encode=lambda rows, context: {'rows': list(rows), 'book': context.book, 'config': asdict(context.config)},
    describe=lambda context: {'symbol': str(context.symbol), 'strategy': str(context.strategy)},
    run=_paper_run,
    complete=lambda store, key, result: _paper_store(store).save_report(key, result),
    load=_paper_load,
)

def _results(store):
    from quanterm.storage.results import ResultStore
    return ResultStore(store)


def _lab(kind: str) -> JobKind:
    """Research-lab jobs: validated request dicts in, chart-ready result documents out."""
    def run(params: Dict[str, Any], progress: Progress, store: Any = None) -> Dict[str, Any]:
        from quanterm.research import lab
        return (lab.run_evaluate if kind == 'research_eval' else lab.run_stats)(params['request'], store=store, progress=progress)

    def describe(request: Dict[str, Any]) -> Dict[str, str]:
        symbols = ','.join(item['symbol'] for item in request['instruments'])[:60]
        return {'symbol': symbols, 'strategy': 'rules' if kind == 'research_eval' else f"stats:{request['test']}"}

    return JobKind(name=kind, queue='research', encode=lambda rows, request: {'request': request}, describe=describe, run=run,
                   complete=lambda store, key, result: _results(store).save(key, kind, result), load=lambda store, key: _results(store).get(key))


def _ml_run(params: Dict[str, Any], progress: Progress, store: Any = None) -> Dict[str, Any]:
    from quanterm.ml.train import train
    return train(params['request'], store=store, progress=progress)


ML_TRAIN = JobKind(name='ml_train', queue='ml', encode=lambda rows, request: {'request': request},
                   describe=lambda request: {'symbol': request['instruments'][0]['symbol'], 'strategy': f"ml:{request['model']['type']}"},
                   run=_ml_run, complete=lambda store, key, result: _results(store).save(key, 'ml_train', result), load=lambda store, key: _results(store).get(key))

KINDS: Dict[str, JobKind] = {kind.name: kind for kind in (RESEARCH, PAPER, _lab('research_eval'), _lab('research_stats'), ML_TRAIN)}

SAFE_ERRORS = (ValueError, KeyError, TypeError, OverflowError)


def safe_error(exc: BaseException) -> str:
    """Domain validation errors are shown to users; anything else stays in the logs."""
    from quanterm.feeds.market_data import MarketDataProviderError
    return str(exc) if isinstance(exc, SAFE_ERRORS + (MarketDataProviderError,)) else 'Backtest failed; check the API logs.'
