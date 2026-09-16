import json
from pathlib import Path

import pytest

from quanterm.cli.backtest import main


def test_cli_writes_replayable_report(tmp_path: Path) -> None:
    output = tmp_path / "report.json"
    main(["--input", "examples/research_ohlcv.csv", "--symbol", "DEMO", "--fast", "2", "--slow", "3", "--output", str(output)])
    report = json.loads(output.read_text())
    assert report["manifest"]["bar_count"] == 6
    assert report["fills"]
    assert "inputs" in report


def test_cli_rejects_unsupported_strategy() -> None:
    with pytest.raises(SystemExit) as error:
        main(["--input", "examples/research_ohlcv.csv", "--symbol", "DEMO", "--strategy", "unknown"])
    assert error.value.code == 2
