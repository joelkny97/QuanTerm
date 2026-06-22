from argparse import Namespace

from quanterm.cli.download_alphavantage_history import build_source_config
from quanterm.cli.download_yahoo_options import build_source_config as build_yahoo_options_source_config
from quanterm.feeds import DataFeedConfigurator


def test_alphavantage_history_cli_uses_api_key_from_yaml(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
providers:
  alpha_vantage:
    base_url: https://www.alphavantage.co/query
    api_key: yaml-key
    interval: 1d
    outputsize: compact
sources:
  alpha_vantage_history:
    type: api_history
    provider: alpha_vantage
    mode: snapshot
"""
    )

    source_config = build_source_config(
        DataFeedConfigurator(),
        Namespace(
            config=str(config_path),
            source="alpha_vantage_history",
            symbol="IBM",
            start="2024-01-01",
            end="2024-01-31",
            interval=None,
            function=None,
            outputsize=None,
            api_key=None,
            api_key_env=None,
            format=None,
            table="ohlcv",
        ),
    )

    assert source_config["api_key"] == "yaml-key"
    assert "api_key_env" not in source_config
    assert source_config["request"] == {
        "symbols": "IBM",
        "start": "2024-01-01",
        "end": "2024-01-31",
        "timeframe": "1d",
    }


def test_alphavantage_history_cli_can_override_yaml_api_key(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
providers:
  alpha_vantage:
    base_url: https://www.alphavantage.co/query
    api_key: yaml-key
sources:
  alpha_vantage_history:
    type: api_history
    provider: alpha_vantage
"""
    )

    source_config = build_source_config(
        DataFeedConfigurator(),
        Namespace(
            config=str(config_path),
            source="alpha_vantage_history",
            symbol=None,
            start=None,
            end=None,
            interval=None,
            function=None,
            outputsize=None,
            api_key="cli-key",
            api_key_env=None,
            format=None,
            table="ohlcv",
        ),
    )

    assert source_config["api_key"] == "cli-key"
    assert "api_key_env" not in source_config


def test_yahoo_options_cli_uses_provider_config_from_yaml(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
providers:
  yahoo_finance:
    base_url: https://query2.finance.yahoo.com
    timeout: 20
sources:
  yahoo_options:
    type: api_options
    provider: yahoo_finance
    symbols: AAPL
    expiration: 2026-06-22
"""
    )

    source_config = build_yahoo_options_source_config(
        DataFeedConfigurator(),
        Namespace(
            config=str(config_path),
            source="yahoo_options",
            symbol=None,
            expiration=None,
            format=None,
            table="options",
        ),
    )

    assert source_config["base_url"] == "https://query2.finance.yahoo.com"
    assert source_config["symbols"] == "AAPL"
    assert str(source_config["expiration"]) == "2026-06-22"


def test_yahoo_options_cli_can_override_symbol_and_expiration(tmp_path):
    config_path = tmp_path / "feeds.yaml"
    config_path.write_text(
        """
providers:
  yahoo_finance:
    base_url: https://query2.finance.yahoo.com
sources:
  yahoo_options:
    type: api_options
    provider: yahoo_finance
    symbols: AAPL
    expiration: 2026-06-22
"""
    )

    source_config = build_yahoo_options_source_config(
        DataFeedConfigurator(),
        Namespace(
            config=str(config_path),
            source="yahoo_options",
            symbol="MSFT",
            expiration="2026-07-17",
            format="sqlite",
            table="option_chain",
        ),
    )

    assert source_config["symbols"] == "MSFT"
    assert source_config["expiration"] == "2026-07-17"
    assert source_config["materialize"] == {"format": "sqlite", "table": "option_chain"}
