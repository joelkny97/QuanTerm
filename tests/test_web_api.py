from typing import Any

import pytest

pytest.importorskip("flask")

from quanterm.research import ResearchConfig, research_backtest
from services.api import create_app


def test_api_and_python_return_identical_metrics(daily_rows: list[dict[str, Any]]) -> None:
    client = create_app().test_client()
    config = dict(symbol="TEST", fast=1, slow=2, initial_cash=120)
    response = client.post("/v1/backtests", json={"rows": daily_rows, "config": config})
    assert response.status_code == 200
    report = response.get_json()
    python_report = research_backtest(daily_rows, ResearchConfig(**config))
    assert report["metrics"] == python_report["metrics"]
    assert report["fills"] == python_report["fills"]
    assert client.get("/").status_code == 200
    assert client.get("/health").get_json() == {"status": "ok"}


@pytest.mark.parametrize("payload", [
    {}, {"rows": [], "config": {"symbol": "TEST"}},
    {"rows": [{}], "config": {"symbol": "TEST", "slow": 1000000000}},
    {"rows": ["not a bar"], "config": {"symbol": "TEST"}},
])
def test_api_bounds_inputs(payload: dict) -> None:
    assert create_app().test_client().post("/v1/backtests", json=payload).status_code == 400


def test_kelly_endpoint() -> None:
    response = create_app().test_client().post("/v1/risk/kelly", json={"win_probability": 0.6, "payoff_ratio": 1, "fraction": 0.5})
    assert response.status_code == 200
    assert response.get_json()["allocated_fraction"] == pytest.approx(0.1)
