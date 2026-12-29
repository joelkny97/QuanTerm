"""The workflow-generated solver: a declarative ``SolverSpec``, validated, then run in code.

The ``solver_author`` agent (or the default) proposes a spec — objective, method, variable
ranges, weighting and constraints — chosen from allowlists and inside hard bounds. It never
writes code or numbers that reach the market: ``validate_spec`` rejects anything outside the
allowlists, and ``solve`` runs the search deterministically with a hard evaluation budget:

- ``grid``: every combination of the variables' values (must fit the budget);
- ``random``: seeded samples, ``max_evaluations`` of them;
- ``scipy``: bounded Powell search (``scipy.optimize.minimize``) over numeric ranges.

Stage ``optimize`` searches **in-sample only**, then sizes the portfolio across symbols with
the existing ``quanterm.risk`` primitives (``minimum_variance_weights``) or inverse
volatility. Every evaluation is counted as a trial for the backtest gate's deflated Sharpe.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

from . import backtests
from .hypothesis import compile_definition
from .stages import FAILED, PASSED, StageContext, StageOutcome

OBJECTIVES = tuple(backtests.OBJECTIVES)
METHODS = ('grid', 'random', 'scipy')
WEIGHTINGS = ('equal', 'inverse_vol', 'min_variance')
# The only tunable variables, with hard bounds no spec may exceed.
HARD_BOUNDS: Dict[str, Tuple[float, float, bool]] = {'window': (10, 250, True), 'entry': (0.25, 3.0, False), 'exit': (-1.0, 1.0, False)}


class _Exhausted(Exception):
    pass


@dataclass(frozen=True)
class SolverSpec:
    objective: str = 'sharpe'
    method: str = 'grid'
    variables: Dict[str, Dict[str, Any]] = field(default_factory=dict)  # name -> {'values': [...]} or {'low', 'high'[, 'step']}
    weighting: str = 'inverse_vol'
    min_trades: int = 5
    max_evaluations: int = 48
    seed: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def default_spec(max_evaluations: int) -> SolverSpec:
    return SolverSpec(variables={'window': {'values': [20, 60, 120]}, 'entry': {'values': [0.5, 1.0, 1.5, 2.0]}, 'exit': {'values': [0.0, 0.5]}},
                      max_evaluations=max_evaluations)


def _grid_values(spec: Mapping[str, Any], integer: bool) -> List[float]:
    if 'values' in spec:
        return list(spec['values'])
    step = spec.get('step')
    if not step:
        raise ValueError('grid variables need values or a step')
    count = int(math.floor((spec['high'] - spec['low']) / step + 1e-9)) + 1
    values = [spec['low'] + i * step for i in range(count)]
    return [int(round(v)) for v in values] if integer else [round(v, 10) for v in values]


def validate_spec(raw: Any, *, max_evaluations: int) -> SolverSpec:
    """A spec from untrusted input (an agent): allowlisted choices, hard bounds, a bounded budget."""
    if isinstance(raw, SolverSpec):
        raw = raw.to_dict()
    if not isinstance(raw, dict) or set(raw) - set(SolverSpec.__dataclass_fields__):
        raise ValueError('solver spec has unknown fields')
    spec = SolverSpec(**raw)
    if spec.objective not in OBJECTIVES:
        raise ValueError(f'objective must be one of {", ".join(OBJECTIVES)}')
    if spec.method not in METHODS:
        raise ValueError(f'method must be one of {", ".join(METHODS)}')
    if spec.weighting not in WEIGHTINGS:
        raise ValueError(f'weighting must be one of {", ".join(WEIGHTINGS)}')
    if type(spec.max_evaluations) is not int or not 1 <= spec.max_evaluations <= max_evaluations:
        raise ValueError(f'max_evaluations must be an integer from 1 to {max_evaluations}')
    if type(spec.min_trades) is not int or not 0 <= spec.min_trades <= 1000 or type(spec.seed) is not int:
        raise ValueError('min_trades and seed must be integers (min_trades 0–1000)')
    if not isinstance(spec.variables, dict) or not spec.variables or set(spec.variables) - set(HARD_BOUNDS):
        raise ValueError(f'variables must be a non-empty subset of {", ".join(HARD_BOUNDS)}')
    for name, var in spec.variables.items():
        low, high, integer = HARD_BOUNDS[name]
        if not isinstance(var, dict) or set(var) - {'values', 'low', 'high', 'step'}:
            raise ValueError(f'variable {name} must give values or low/high[/step]')
        numbers = list(var['values']) if 'values' in var else [var.get('low'), var.get('high')] + ([var['step']] if var.get('step') is not None else [])
        if not numbers or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in numbers):
            raise ValueError(f'variable {name} needs finite numbers')
        bounded = list(var['values']) if 'values' in var else [var['low'], var['high']]
        if min(bounded) < low or max(bounded) > high or ('low' in var and var['low'] > var['high']):
            raise ValueError(f'variable {name} must stay within [{low:g}, {high:g}]')
        if 'step' in var and var['step'] is not None and var['step'] <= 0:
            raise ValueError(f'variable {name} step must be positive')
        if spec.method == 'scipy' and 'values' in var and len(var['values']) > 1:
            raise ValueError('scipy searches numeric ranges; give low/high (a single value fixes a variable)')
    if spec.method == 'grid':
        size = 1
        for name, var in spec.variables.items():
            size *= len(_grid_values(var, HARD_BOUNDS[name][2]))
        if size > spec.max_evaluations:
            raise ValueError(f'the grid has {size} points; the budget is {spec.max_evaluations}')
    return spec


def solve(spec: SolverSpec, objective: Callable[[Dict[str, Any]], Optional[float]]) -> Dict[str, Any]:
    """Maximize ``objective`` (None = infeasible) within the spec's budget; returns the best and every trial value."""
    history: List[Tuple[Dict[str, Any], Optional[float]]] = []

    def evaluate(params: Dict[str, Any]) -> Optional[float]:
        if len(history) >= spec.max_evaluations:
            raise _Exhausted
        value = objective(params)
        value = value if value is not None and math.isfinite(value) else None
        history.append((dict(params), value))
        return value

    names = list(spec.variables)
    integer = {name: HARD_BOUNDS[name][2] for name in names}
    try:
        if spec.method == 'grid':
            for combo in itertools.product(*(_grid_values(spec.variables[n], integer[n]) for n in names)):
                evaluate(dict(zip(names, combo)))
        elif spec.method == 'random':
            rng = np.random.default_rng(spec.seed)
            for _ in range(spec.max_evaluations):
                point = {}
                for name in names:
                    var = spec.variables[name]
                    if 'values' in var:
                        point[name] = var['values'][int(rng.integers(len(var['values'])))]
                    else:
                        value = float(rng.uniform(var['low'], var['high']))
                        point[name] = int(round(value)) if integer[name] else value
                evaluate(point)
        else:
            from scipy.optimize import minimize
            fixed = {n: spec.variables[n]['values'][0] for n in names if 'values' in spec.variables[n]}
            free = [n for n in names if n not in fixed]
            bounds = [(spec.variables[n]['low'], spec.variables[n]['high']) for n in free]

            def loss(x: np.ndarray) -> float:
                point = {**fixed, **{n: (int(round(v)) if integer[n] else float(v)) for n, v in zip(free, x)}}
                value = evaluate(point)
                return -value if value is not None else 1e6
            if free:
                minimize(loss, x0=np.array([(lo + hi) / 2 for lo, hi in bounds]), method='Powell', bounds=bounds,
                         options={'maxfev': spec.max_evaluations, 'xtol': 1e-3, 'ftol': 1e-6})
            else:
                evaluate(dict(fixed))
    except _Exhausted:
        pass
    feasible = [(params, value) for params, value in history if value is not None]
    best = max(feasible, key=lambda pair: pair[1]) if feasible else (None, None)
    return {'best_params': best[0], 'best_value': best[1], 'evaluations': len(history), 'feasible': len(feasible),
            'values': [value for _, value in feasible]}


def weights(returns: Dict[str, pd.Series], method: str) -> Tuple[Dict[str, float], str]:
    """Portfolio weights summing to 1 from in-sample strategy returns, using the risk primitives."""
    symbols = list(returns)
    if len(symbols) == 1:
        return {symbols[0]: 1.0}, 'single'
    frame = pd.concat(returns, axis=1).fillna(0.0)
    vol = frame.std(ddof=1).replace(0, np.nan)
    inverse = (1 / vol).fillna(0.0)
    fallback = {s: float(inverse[s] / inverse.sum()) for s in symbols} if inverse.sum() > 0 else {s: 1 / len(symbols) for s in symbols}
    if method == 'equal':
        return {s: 1 / len(symbols) for s in symbols}, 'equal'
    if method == 'inverse_vol':
        return fallback, 'inverse_vol'
    from quanterm.risk.calculators import minimum_variance_weights
    try:
        found = minimum_variance_weights(frame.cov().to_numpy())['weights']
    except ValueError:
        return fallback, 'inverse_vol (covariance not well conditioned for min_variance)'
    if min(found) < 0:
        return fallback, 'inverse_vol (min_variance wanted short weights; long-only book)'
    return {s: float(w) for s, w in zip(symbols, found)}, 'min_variance'


def optimize(context: StageContext) -> StageOutcome:
    config = context.config
    chosen = context.outputs['hypothesis']
    built = context.outputs['feature_build']
    clean = context.outputs['qc_gate']['passed']
    spec, chooser = default_spec(int(config['max_evaluations'])), 'default'
    if context.agents is not None:
        proposed = context.agents.author_solver(spec, context)
        if proposed is not None:
            try:
                spec, chooser = validate_spec(proposed, max_evaluations=int(config['max_evaluations'])), 'model'
            except ValueError as exc:
                context.agents.note('solver_author', f'proposed spec rejected: {exc}; using the default')
    spec = validate_spec(spec, max_evaluations=int(config['max_evaluations']))
    symbols = context.outputs['stat_gate']['usable']
    in_sample = {}
    for symbol in symbols:
        frame = context.artifacts.open(clean[symbol]['artifact'])
        in_sample[symbol] = frame[frame.index < pd.Timestamp(built['splits'][symbol], tz='UTC')]
    measure = backtests.OBJECTIVES[spec.objective]

    def run_all(params: Dict[str, Any]) -> Optional[Dict[str, pd.Series]]:
        definition = compile_definition(chosen['pipeline'], chosen['direction'], {**chosen['defaults'], **params}, allow_short=bool(config['allow_short']))
        out = {}
        for symbol, frame in in_sample.items():
            report = backtests.run(symbol, frame, definition, config)
            if backtests.trades(report) < spec.min_trades:
                return None
            out[symbol] = backtests.returns(report)
        return out

    def objective(params: Dict[str, Any]) -> Optional[float]:
        series = run_all(params)
        if series is None:
            return None
        return measure(pd.concat(series, axis=1).fillna(0.0).mean(axis=1))

    result = solve(spec, objective)
    output = {'spec': spec.to_dict(), 'chooser': chooser, 'evaluations': result['evaluations'], 'feasible': result['feasible'],
              'trial_values': result['values'], 'objective': spec.objective}
    if result['best_params'] is None:
        return StageOutcome(FAILED, f"no parameter set met the constraints in-sample ({result['evaluations']} tried, min {spec.min_trades} trades)", output=output)
    params = {**chosen['defaults'], **result['best_params']}
    definition = compile_definition(chosen['pipeline'], chosen['direction'], params, allow_short=bool(config['allow_short']))
    per_symbol = run_all(result['best_params']) or {}
    allocation, used = weights(per_symbol, spec.weighting)
    output.update(best_params=params, best_value=result['best_value'], definition=definition, weights=allocation, weighting_used=used)
    return StageOutcome(PASSED, f"best in-sample {spec.objective} {result['best_value']:.2f} with {params} "
                                f"after {result['evaluations']} evaluation(s); weights by {used}", output=output)
