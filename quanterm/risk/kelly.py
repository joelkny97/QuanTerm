"""Two-outcome Kelly sizing with explicit fractional sizing and caps."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class KellySizing:
    full_kelly: float
    allocated_fraction: float


def binary_kelly(
    win_probability: float, payoff_ratio: float, *, fraction: float = 1.0, cap: float = 1.0,
) -> KellySizing:
    """Return stake-at-risk fractions, not stock portfolio notional weights.

    A win earns payoff_ratio per unit staked; a loss forfeits the stake.
    Probabilities/payoffs are supplied estimates, never inferred from indicators.
    """
    values = (win_probability, payoff_ratio, fraction, cap)
    if not all(isfinite(value) for value in values):
        raise ValueError("Kelly inputs must be finite")
    if not 0 <= win_probability <= 1 or payoff_ratio <= 0:
        raise ValueError("require probability in [0, 1] and payoff_ratio > 0")
    if not 0 < fraction <= 1 or not 0 <= cap <= 1:
        raise ValueError("require fraction in (0, 1] and cap in [0, 1]")
    full = win_probability - (1 - win_probability) / payoff_ratio
    return KellySizing(full_kelly=full, allocated_fraction=min(cap, fraction * max(0.0, full)))
