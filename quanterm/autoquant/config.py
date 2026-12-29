"""AutoQuant run configuration and request validation.

Every threshold a gate uses lives here with a documented default, so a run is reproducible
from its recorded config and ``as_of``. Budgets bound model and tool use (fed to
``RunLimits`` and the context guard). ``mode`` controls whether a passing run only reports
(``shadow``, the default) or registers paper signals (``paper``); the deployment can cap it
with ``QUANTERM_AUTOQUANT_MODE`` (see ``control.effective_mode``).
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

from quanterm.agents.contracts import RunLimits

MAX_UNIVERSE = 50
MAX_REQUEST_CHARS = 2000
MAX_SYMBOL_CHARS = 20
_RUNTIME = re.compile(r'[A-Za-z0-9_-]{1,64}')
UNIVERSES = ('technical', 'fundamental', 'options', 'social')
MODES = ('shadow', 'paper')
MODELS = ('auto', 'off')

# name: (low, high) inclusive bounds for numeric fields; ints are checked as ints.
_BOUNDS: Dict[str, Tuple[float, float]] = {
    'max_model_calls': (1, 50), 'max_tool_calls': (1, 200), 'max_output_tokens': (64, 16000), 'max_context_tokens': (256, 200000),
    'model_timeout_seconds': (1, 3600), 'sandbox_cell_timeout': (1, 86400),
    'history_days': (120, 7300), 'min_symbols': (1, MAX_UNIVERSE),
    'qc_min_rows': (30, 10000), 'qc_max_missing': (0, 0.5), 'qc_max_ffill': (0, 10), 'qc_max_abs_return': (0.05, 5),
    'qc_max_extreme': (0, 100), 'qc_min_coverage': (0.1, 1), 'qc_max_stale_days': (0, 60), 'data_max_lag_sessions': (0, 30),
    'stat_min_observations': (30, 10000),
    'feature_horizon': (1, 60), 'feature_min_t': (0, 20), 'feature_max_selected': (1, 10), 'in_sample_fraction': (0.3, 0.9),
    'commission_bps': (0, 500), 'slippage_bps': (0, 500), 'max_evaluations': (1, 512),
    'gate_min_oos_sharpe': (-5, 10), 'gate_min_dsr': (0, 1), 'gate_min_oos_trades': (0, 1000),
}


@dataclass(frozen=True)
class AutoQuantConfig:
    # Budgets (model/tool/token limits feed RunLimits; max_context_tokens bounds every model context)
    max_model_calls: int = 4
    max_tool_calls: int = 8
    max_output_tokens: int = 2048
    max_context_tokens: int = 4000
    model_timeout_seconds: float = 60.0
    model: str = 'auto'  # 'auto': use the configured LLM when available, else deterministic choices; 'off': never call a model
    # Sandbox
    runtime: str = 'local'  # notebook runtime for the run's sandbox: 'local' or the id of one of the user's saved runtimes
    sandbox_cell_timeout: float = 1800.0  # seconds before a sandbox cell is interrupted
    # Data and QC gate
    history_days: int = 1825  # 5 years: shorter samples rarely carry enough evidence once the search is deflated
    min_symbols: int = 1
    qc_min_rows: int = 250
    qc_max_missing: float = 0.05
    qc_max_ffill: int = 3
    qc_max_abs_return: float = 0.5
    qc_max_extreme: int = 2
    qc_min_coverage: float = 0.85
    qc_max_stale_days: int = 5
    # Freshness: data that is stale (the provider failed and the cache answered) or lags as_of by more than
    # data_max_lag_sessions is fetched again with the cache bypassed; what is still stale fails its symbol unless allowed.
    data_max_lag_sessions: int = 2
    allow_stale_data: bool = False
    refresh_live_data: bool = True  # capture options chains / fetch news before features need them (runs as of today only)
    # Statistical gate
    stat_min_observations: int = 250
    # Features (screened on the in-sample window only)
    feature_universes: Tuple[str, ...] = ('technical',)
    feature_horizon: int = 5
    feature_min_t: float = 2.0
    feature_max_selected: int = 3
    in_sample_fraction: float = 0.7
    # Backtests, solver and the backtest gate
    commission_bps: float = 1.0
    slippage_bps: float = 2.0
    allow_short: bool = False
    max_evaluations: int = 48
    gate_min_oos_sharpe: float = 0.5
    gate_min_dsr: float = 0.9
    gate_min_oos_trades: int = 5
    # Output
    mode: str = 'shadow'  # 'shadow': report only; 'paper': register paper signals for a passing run

    def __post_init__(self) -> None:
        for name, (low, high) in _BOUNDS.items():
            value = getattr(self, name)
            integer = isinstance(next(f for f in fields(self) if f.name == name).default, int)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or (integer and type(value) is not int):
                raise ValueError(f'{name} must be {"an integer" if integer else "a number"}')
            if not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{name} must be between {low:g} and {high:g}')
        if not isinstance(self.runtime, str) or not _RUNTIME.fullmatch(self.runtime):
            raise ValueError("runtime must be 'local' or a saved notebook runtime id")
        universes = tuple(self.feature_universes) if isinstance(self.feature_universes, (list, tuple)) else ()
        if not universes or set(universes) - set(UNIVERSES):
            raise ValueError(f'feature_universes must be a non-empty subset of {", ".join(UNIVERSES)}')
        object.__setattr__(self, 'feature_universes', tuple(dict.fromkeys(universes)))
        if self.mode not in MODES:
            raise ValueError(f'mode must be one of {", ".join(MODES)}')
        if self.model not in MODELS:
            raise ValueError(f'model must be one of {", ".join(MODELS)}')
        for flag in ('allow_short', 'allow_stale_data', 'refresh_live_data'):
            if not isinstance(getattr(self, flag), bool):
                raise ValueError(f'{flag} must be true or false')

    def limits(self) -> RunLimits:
        """The per-model-run budget enforced by ``quanterm.agents.WorkflowAgentService``."""
        return RunLimits(max_model_calls=self.max_model_calls, max_tool_calls=self.max_tool_calls,
                         max_output_tokens=self.max_output_tokens, timeout_seconds=float(self.model_timeout_seconds))

    @classmethod
    def from_dict(cls, data: Any) -> 'AutoQuantConfig':
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError('config must be an object')
        unknown = set(data) - {item.name for item in fields(cls)}
        if unknown:
            raise ValueError(f'unknown config fields: {", ".join(sorted(unknown))}')
        return cls(**data)


def _as_of(value: Any) -> str:
    if value in (None, ''):
        return datetime.now(timezone.utc).isoformat()
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError('as_of must be an ISO-8601 timestamp') from exc
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError('as_of must include a timezone')
    return moment.isoformat()


def validate_request(body: Any) -> Dict[str, Any]:
    """Normalize an AutoQuant run request; raise ValueError with a user-facing message when invalid."""
    if not isinstance(body, dict):
        raise ValueError('expected a JSON object')
    unknown = set(body) - {'request', 'universe', 'as_of', 'config'}
    if unknown:
        raise ValueError(f'unknown fields: {", ".join(sorted(unknown))}')
    prompt = str(body.get('request') or '').strip()
    if not prompt:
        raise ValueError('request must not be blank')
    if len(prompt) > MAX_REQUEST_CHARS:
        raise ValueError(f'request must be at most {MAX_REQUEST_CHARS} characters')
    universe = body.get('universe') or []
    if not isinstance(universe, list) or len(universe) > MAX_UNIVERSE:
        raise ValueError(f'universe must be a list of at most {MAX_UNIVERSE} symbols')
    symbols = []
    for item in universe:
        symbol = str(item).strip().upper() if isinstance(item, str) else ''
        if not symbol or len(symbol) > MAX_SYMBOL_CHARS:
            raise ValueError('universe entries must be non-empty symbols')
        symbols.append(symbol)
    config = asdict(AutoQuantConfig.from_dict(body.get('config')))
    config['feature_universes'] = list(config['feature_universes'])
    return {'request': prompt, 'universe': list(dict.fromkeys(symbols)), 'as_of': _as_of(body.get('as_of')), 'config': config}
