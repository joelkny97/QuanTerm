import numpy as np
import pytest

from quanterm.analytics import performance_metrics


def test_hand_calculated_drawdown_volatility_and_sharpe() -> None:
    result = performance_metrics([100, 110, 99], periods_per_year=1)
    assert result["total_return"] == pytest.approx(-0.01)
    assert result["max_drawdown"] == pytest.approx(0.1)
    assert result["annualized_volatility"] == pytest.approx(np.sqrt(0.02))
    assert result["sharpe"] == pytest.approx(0, abs=1e-12)
    excess = performance_metrics([100, 110, 99], periods_per_year=1, risk_free_per_period=0.01)
    assert excess["sharpe"] == pytest.approx(-0.01 / np.sqrt(0.02))


def test_zero_variance_and_short_sample_sharpe_are_undefined() -> None:
    assert performance_metrics([100, 100, 100])["sharpe"] is None
    assert performance_metrics([100, 110])["sharpe"] is None
    with pytest.raises(ValueError):
        performance_metrics([100])
