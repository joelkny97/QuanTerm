import pytest

from quanterm.risk import binary_kelly


def test_binary_kelly_fraction_cap_and_negative_edge() -> None:
    assert binary_kelly(0.6, 1).full_kelly == pytest.approx(0.2)
    assert binary_kelly(0.6, 1, fraction=0.5).allocated_fraction == pytest.approx(0.1)
    assert binary_kelly(0.6, 1, cap=0.05).allocated_fraction == pytest.approx(0.05)
    assert binary_kelly(0.4, 1).allocated_fraction == 0


@pytest.mark.parametrize("kwargs", [
    {"win_probability": 1.1}, {"payoff_ratio": 0}, {"fraction": 0},
    {"cap": -1}, {"cap": 1.1}, {"payoff_ratio": float("inf")},
])
def test_invalid_kelly_inputs(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        binary_kelly(**dict({"win_probability": 0.6, "payoff_ratio": 1}, **kwargs))
