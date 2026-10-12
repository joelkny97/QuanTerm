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
    run: Callable[[Dict[str, Any], Progress], Dict[str, Any]]
    complete: Callable[[Any, str, Dict[str, Any]], None]
    load: Callable[[Any, str], Optional[Dict[str, Any]]]


def _research_run(params: Dict[str, Any], progress: Progress) -> Dict[str, Any]:
    from quanterm.research import ResearchConfig, research_backtest
    progress(0.1, 'simulating')
    return research_backtest(params['rows'], ResearchConfig(**params['config']), source='api_inline_rows')


def _paper_run(params: Dict[str, Any], progress: Progress) -> Dict[str, Any]:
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

KINDS: Dict[str, JobKind] = {kind.name: kind for kind in (RESEARCH, PAPER)}

SAFE_ERRORS = (ValueError, KeyError, TypeError, OverflowError)


def safe_error(exc: BaseException) -> str:
    """Domain validation errors are shown to users; anything else stays in the logs."""
    return str(exc) if isinstance(exc, SAFE_ERRORS) else 'Backtest failed; check the API logs.'
