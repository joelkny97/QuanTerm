"""The real AutoQuant pipeline: every stage in ``PIPELINE`` wired to its implementation.

Dependencies that touch the outside world are injectable so tests and evaluations run offline:
``fetch`` (daily history), ``refetch`` (the same, cache bypassed, for stale data), ``company``
(point-in-time company data for non-technical features), ``refresher`` (live options/news
snapshots) and ``arm`` (paper-signal registration). Defaults use QuanTerm's shared services; a
custom ``fetch`` gets no ``refetch`` unless one is passed, so offline runs never reach a provider.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Tuple

from .checks import backtest_gate
from .data import Fetch, data_pull, default_fetch
from .features import CompanyLoader, default_company, feature_build
from .freshness import default_refresher, history_refetch
from .generate import Arm, signal_gen
from .hypothesis import hypothesis
from .qc import qc_gate
from .solver import optimize
from .stages import PIPELINE, Stage
from .stats import stat_gate


def default_stages(*, fetch: Optional[Fetch] = None, refetch: Optional[Fetch] = None, company: Optional[CompanyLoader] = default_company,
                   refresher: Optional[Callable[[Any], Any]] = ..., arm: Optional[Callable[[Any], Arm]] = None) -> Tuple[Stage, ...]:
    if refetch is None and fetch is None:
        refetch = history_refetch
    if refresher is ...:
        refresher = default_refresher if company is not None else None
    implementations = {
        'data_pull': data_pull(fetch or default_fetch, refetch),
        'qc_gate': qc_gate,
        'stat_gate': stat_gate,
        'feature_build': feature_build(company, refresher),
        'hypothesis': hypothesis,
        'optimize': optimize,
        'backtest_gate': backtest_gate,
        'signal_gen': signal_gen(arm),
    }
    return tuple(Stage(name, gate, implementations[name]) for name, gate in PIPELINE)
