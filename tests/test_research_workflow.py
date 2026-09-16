import json
from typing import Any

from quanterm.research import ResearchConfig, research_backtest


def test_report_roundtrips_and_replays_saved_inputs(daily_rows: list[dict[str, Any]]) -> None:
    config = ResearchConfig("TEST", fast=1, slow=2, initial_cash=120)
    result = research_backtest(daily_rows, config)
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["features"]["returns"][0] is None
    assert result["snapshots"][-1]["equity"] == 115
    assert result["benchmark_metrics"]["total_return"] == 0
    replay = research_backtest(result["inputs"], config)
    assert replay == result


def test_data_hash_changes_when_inputs_change(daily_rows: list[dict[str, Any]]) -> None:
    config = ResearchConfig("TEST", fast=1, slow=2)
    first = research_backtest(daily_rows, config)
    daily_rows[-1]["close"] = 11
    second = research_backtest(daily_rows, config)
    assert first["manifest"]["input_sha256"] != second["manifest"]["input_sha256"]
