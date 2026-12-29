"""Stage ``backtest_gate``: the optimized candidate must survive held-out data and overfitting checks.

Each weighted symbol is backtested once over its whole history (signals stay causal, so the
out-of-sample window warms up on in-sample data) and the portfolio's daily returns are split
at the in-sample boundary the feature and solver stages used. All criteria must pass:

1. out-of-sample Sharpe ≥ ``gate_min_oos_sharpe``;
2. at least ``gate_min_oos_trades`` out-of-sample fills;
3. out-of-sample Sharpe stays positive at **twice** the configured costs;
4. stability: shifting the entry threshold one step either way keeps out-of-sample Sharpe positive
   (no knife-edge optimum);
5. deflated Sharpe ratio ≥ ``gate_min_dsr`` (Bailey & López de Prado, 2014): the probability that
   the in-sample Sharpe beats the best Sharpe expected by chance from *every* trial run —
   features tried + hypotheses considered + solver evaluations — with skew/kurtosis correction.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional

import pandas as pd

from . import backtests
from .artifacts import json_safe
from .hypothesis import compile_definition
from .solver import HARD_BOUNDS
from .stages import FAILED, PASSED, StageContext, StageOutcome

EULER_GAMMA = 0.5772156649
ENTRY_STEP = 0.25


def deflated_sharpe(returns: pd.Series, *, trials: int) -> Optional[float]:
    """P(true Sharpe > expected maximum of ``trials`` Sharpes under no skill); per-period Sharpes throughout.

    The null variance of a Sharpe estimate is ~1/T (Lo, 2002). We use it rather than the dispersion
    of the solver's trial Sharpes: grid trials are neighbouring parameter sets on one signal, so they
    differ for real reasons and their dispersion overstates luck. Counting every trial as independent
    (they are strongly correlated) keeps the threshold conservative.
    """
    from scipy.stats import kurtosis, norm, skew
    values = returns.dropna().to_numpy(dtype=float)
    if len(values) < 30 or values.std(ddof=1) < 1e-12:
        return None
    sr = values.mean() / values.std(ddof=1)
    t = len(values)
    trials = max(int(trials), 1)
    variance = 1.0 / t
    if trials == 1:
        threshold = 0.0
    else:
        threshold = math.sqrt(variance) * ((1 - EULER_GAMMA) * norm.ppf(1 - 1 / trials) + EULER_GAMMA * norm.ppf(1 - 1 / (trials * math.e)))
    gamma3, gamma4 = float(skew(values)), float(kurtosis(values, fisher=False))
    denominator = 1 - gamma3 * sr + (gamma4 - 1) / 4 * sr * sr
    if denominator <= 0:
        return None
    return float(norm.cdf((sr - threshold) * math.sqrt(t - 1) / math.sqrt(denominator)))


def portfolio(per_symbol: Mapping[str, pd.Series], allocation: Mapping[str, float]) -> pd.Series:
    frame = pd.concat({symbol: series for symbol, series in per_symbol.items()}, axis=1).fillna(0.0)
    return sum(frame[symbol] * allocation.get(symbol, 0.0) for symbol in frame.columns)


def backtest_gate(context: StageContext) -> StageOutcome:
    config = context.config
    optimized = context.outputs['optimize']
    chosen = context.outputs['hypothesis']
    built = context.outputs['feature_build']
    clean = context.outputs['qc_gate']['passed']
    allocation = {symbol: w for symbol, w in optimized['weights'].items() if w > 0}
    frames = {symbol: context.artifacts.open(clean[symbol]['artifact']) for symbol in allocation}
    splits = {symbol: pd.Timestamp(built['splits'][symbol], tz='UTC') for symbol in allocation}
    boundary = min(splits.values())

    def oos(definition: Mapping[str, Any], multiplier: float = 1.0) -> tuple:
        returns, trades = {}, 0
        for symbol, frame in frames.items():
            report = backtests.run(symbol, frame, definition, config, cost_multiplier=multiplier)
            returns[symbol] = backtests.returns(report)
            trades += backtests.trades(report, since=splits[symbol])
        combined = portfolio(returns, allocation)
        return combined, trades

    combined, oos_trades = oos(optimized['definition'])
    in_sample, out_sample = backtests.split(combined, boundary)
    oos_sharpe, is_sharpe = backtests.sharpe(out_sample), backtests.sharpe(in_sample)
    costly, _ = oos(optimized['definition'], 2.0)
    costly_sharpe = backtests.sharpe(backtests.split(costly, boundary)[1])
    neighbors: Dict[str, Optional[float]] = {}
    low, high, _ = HARD_BOUNDS['entry']
    for shift in (-ENTRY_STEP, ENTRY_STEP):
        entry = min(max(optimized['best_params']['entry'] + shift, low), high)
        if entry == optimized['best_params']['entry']:
            continue
        definition = compile_definition(chosen['pipeline'], chosen['direction'], {**optimized['best_params'], 'entry': entry},
                                        allow_short=bool(config['allow_short']))
        neighbors[f'entry={entry:g}'] = backtests.sharpe(backtests.split(oos(definition)[0], boundary)[1])
    trials = int(built['tried']) + len(chosen['candidates']) + int(optimized['evaluations'])
    dsr = deflated_sharpe(in_sample, trials=trials)
    criteria = {
        'oos_sharpe': (oos_sharpe is not None and oos_sharpe >= config['gate_min_oos_sharpe'],
                       f"out-of-sample Sharpe {oos_sharpe if oos_sharpe is None else round(oos_sharpe, 2)} (need ≥ {config['gate_min_oos_sharpe']:g})"),
        'oos_trades': (oos_trades >= config['gate_min_oos_trades'], f"{oos_trades} out-of-sample fills (need ≥ {config['gate_min_oos_trades']})"),
        'cost_sensitivity': (costly_sharpe is not None and costly_sharpe > 0,
                             f"out-of-sample Sharpe at 2× costs {costly_sharpe if costly_sharpe is None else round(costly_sharpe, 2)} (need > 0)"),
        'stability': (bool(neighbors) and all(value is not None and value > 0 for value in neighbors.values()),
                      'neighbouring entry thresholds: ' + ', '.join(f"{k} → {'n/a' if v is None else round(v, 2)}" for k, v in neighbors.items())),
        'deflated_sharpe': (dsr is not None and dsr >= config['gate_min_dsr'],
                            f"deflated Sharpe {dsr if dsr is None else round(dsr, 3)} over {trials} trials (need ≥ {config['gate_min_dsr']:g})"),
    }
    failures = [message for ok, message in criteria.values() if not ok]
    output = json_safe({'oos_sharpe': oos_sharpe, 'is_sharpe': is_sharpe, 'oos_trades': oos_trades, 'cost_2x_oos_sharpe': costly_sharpe,
                        'neighbors': neighbors, 'deflated_sharpe': dsr, 'trials': trials, 'boundary': boundary.date().isoformat(),
                        'criteria': {name: {'passed': ok, 'detail': message} for name, (ok, message) in criteria.items()},
                        'oos_days': len(out_sample), 'weights': allocation})
    if failures:
        return StageOutcome(FAILED, f"{len(failures)} of {len(criteria)} checks failed: " + '; '.join(failures), output=output)
    return StageOutcome(PASSED, f"all {len(criteria)} checks passed: out-of-sample Sharpe {oos_sharpe:.2f}, deflated Sharpe {dsr:.3f} over {trials} trials", output=output)
