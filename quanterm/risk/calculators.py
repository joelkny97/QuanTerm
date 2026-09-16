"""Pure research calculators. Returns and covariance must share a time horizon."""
from math import floor, isfinite, sqrt
import numpy as np


def historical_tail_risk(returns, confidence=0.95):
    """Empirical loss quantile and mean worst-tail loss, including partial mass.

    Loss = -simple return. Negative results indicate gains, not losses.
    No horizon scaling or distributional assumption is applied.
    """
    values = np.asarray(returns, dtype=float)
    if values.ndim != 1 or len(values) < 2 or not np.isfinite(values).all() or np.any(values < -1):
        raise ValueError('provide at least two finite simple returns >= -1')
    if not isfinite(confidence) or not 0 < confidence < 1:
        raise ValueError('confidence must be in (0, 1)')
    losses = np.sort(-values)[::-1]
    mass = len(values) * (1 - confidence)
    nearest = round(mass)
    if nearest > 0 and abs(mass - nearest) < 1e-12:
        mass = float(nearest)
    whole = int(floor(mass))
    tail = (losses[:whole].sum() + (mass - whole) * losses[min(whole, len(values)-1)]) / mass
    index = min(len(values)-1, int(np.ceil(mass))-1)
    return {'value_at_risk': float(losses[max(0, index)]), 'expected_shortfall': float(tail), 'confidence': confidence, 'observations': len(values)}


def stop_position_size(equity, entry_price, stop_price, risk_fraction=0.01, max_weight=1.0):
    """Long-only integer shares capped by both stop risk and notional capital.

    Stops are sizing assumptions; gaps, fees and slippage can exceed this risk.
    """
    if not all(isfinite(x) for x in (equity, entry_price, stop_price, risk_fraction, max_weight)):
        raise ValueError('inputs must be finite')
    if equity <= 0 or not 0 < stop_price < entry_price or not 0 <= risk_fraction <= 1 or not 0 <= max_weight <= 1:
        raise ValueError('require positive equity, 0 < stop < entry and fractions in [0, 1]')
    shares = floor(min(equity*risk_fraction/(entry_price-stop_price), equity*max_weight/entry_price))
    return {'shares': shares, 'notional': shares*entry_price, 'planned_loss': shares*(entry_price-stop_price)}


def volatility_target(observed_volatility, target_volatility, max_weight=1.0):
    """Volatilities must use the same annualization; cap may permit leverage."""
    if not all(isfinite(x) for x in (observed_volatility, target_volatility, max_weight)) or observed_volatility <= 0 or target_volatility < 0 or max_weight < 0:
        raise ValueError('require positive observed volatility and nonnegative target/cap')
    return {'weight': min(max_weight, target_volatility/observed_volatility)}


def _covariance(covariance):
    cov = np.asarray(covariance, dtype=float)
    if cov.ndim != 2 or cov.shape[0] == 0 or cov.shape[0] != cov.shape[1] or not np.isfinite(cov).all() or not np.allclose(cov, cov.T, rtol=1e-10, atol=1e-12):
        raise ValueError('covariance must be finite, square and symmetric')
    if np.linalg.eigvalsh(cov).min() < -1e-12:
        raise ValueError('covariance must be positive semidefinite')
    return cov


def portfolio_risk(weights, covariance):
    """Signed component volatility; negative contributions denote hedges."""
    cov = _covariance(covariance)
    w = np.asarray(weights, dtype=float)
    if w.shape != (len(cov),) or not np.isfinite(w).all():
        raise ValueError('finite weights must match covariance dimensions')
    vol = sqrt(max(0.0, float(w @ cov @ w)))
    contributions = w*(cov @ w)/vol if vol else np.zeros(len(w))
    return {'volatility': vol, 'component_volatility': contributions.tolist(), 'gross_exposure': float(np.abs(w).sum())}


def minimum_variance_weights(covariance):
    """Fully invested unconstrained GMV: C^-1 1 / (1' C^-1 1).

    Weights may be negative or leveraged. Not a long-only optimizer.
    Reject singular/ill-conditioned inputs rather than silently regularizing.
    """
    cov = _covariance(covariance)
    if np.linalg.eigvalsh(cov).min() <= 0 or np.linalg.cond(cov) > 1e12:
        raise ValueError('optimization requires well-conditioned positive definite covariance')
    raw = np.linalg.solve(cov, np.ones(len(cov)))
    weights = raw/raw.sum()
    return {'weights': weights.tolist(), **portfolio_risk(weights, cov)}
