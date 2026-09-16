import numpy as np
import pytest

from quanterm.analytics import RollingMean, rolling_volatility, simple_returns, sma


def test_returns_and_sma_against_manual_values() -> None:
    np.testing.assert_allclose(simple_returns([100, 110, 99]), [np.nan, 0.1, -0.1], equal_nan=True)
    np.testing.assert_allclose(sma([1, 2, 3, 4], 2), [np.nan, 1.5, 2.5, 3.5], equal_nan=True)


def test_incremental_mean_matches_batch_after_ring_wrap() -> None:
    values = np.arange(1.0, 21.0)
    state = RollingMean(3)
    incremental = [state.update(x) for x in values]
    np.testing.assert_allclose(incremental[2:], np.arange(2.0, 20.0))
    np.testing.assert_allclose(incremental, sma(values, 3), equal_nan=True)


def test_volatility_uses_sample_returns_and_complete_window() -> None:
    actual = rolling_volatility([100, 110, 99, 108.9], 2, periods_per_year=1)
    np.testing.assert_allclose(actual, [np.nan, np.nan, np.sqrt(0.02), np.sqrt(0.02)], equal_nan=True)


@pytest.mark.parametrize("values", [[0, 1], [1, float("inf")], [[1, 2]], [-1, 1]])
def test_invalid_prices_fail(values: list) -> None:
    with pytest.raises(ValueError):
        simple_returns(values)


@pytest.mark.parametrize("window", [0, -1, True, 2.5])
def test_invalid_window_fails(window: object) -> None:
    with pytest.raises(ValueError):
        sma([1, 2], window)
