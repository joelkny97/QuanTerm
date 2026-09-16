"""Performance statistics from equity including the initial capital point."""
from __future__ import annotations

from typing import Dict, Optional, Sequence

import numpy as np

from .indicators import _array, _window, simple_returns


def drawdown_series(equity: Sequence[float]) -> np.ndarray:
    """Fraction below the running peak; include initial capital in the input."""
    values = _array(equity, positive=True)
    if not values.size:
        return values.copy()
    return 1 - values / np.maximum.accumulate(values)


def performance_metrics(
    equity: Sequence[float], *, periods_per_year: int = 252, risk_free_per_period: float = 0.0,
) -> Dict[str, Optional[float]]:
    _window(periods_per_year)
    values = _array(equity, positive=True)
    if values.size < 2:
        raise ValueError("equity needs initial capital and at least one observation")
    if not np.isfinite(risk_free_per_period) or risk_free_per_period <= -1:
        raise ValueError("risk-free period return must be finite and greater than -1")
    returns = simple_returns(values)[1:]
    excess = returns - risk_free_per_period
    volatility = float(np.std(excess, ddof=1)) if returns.size >= 2 else None
    return {
        "total_return": float(values[-1] / values[0] - 1),
        "max_drawdown": float(np.max(drawdown_series(values))),
        "annualized_volatility": volatility * np.sqrt(periods_per_year) if volatility is not None else None,
        "sharpe": float(np.sqrt(periods_per_year) * excess.mean() / volatility) if volatility is not None and volatility > 1e-12 else None,
    }
