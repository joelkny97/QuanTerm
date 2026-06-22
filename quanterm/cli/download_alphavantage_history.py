"""Download Alpha Vantage historical bars into a local file."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from quanterm.feeds import DataFeedConfigurator


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(Path("configs") / "data_sources.yaml"), help="Feed config file")
    parser.add_argument("--source", default="alpha_vantage_history", help="History source name in the config")
    parser.add_argument("--symbol", help="Symbol to download; overrides config request.symbols")
    parser.add_argument("--start", help="Start date; overrides config request.start")
    parser.add_argument("--end", help="End date; overrides config request.end")
    parser.add_argument("--interval", help="Timeframe/interval; overrides config interval and request.timeframe")
    parser.add_argument("--function", help="Alpha Vantage history function; overrides config history_function")
    parser.add_argument("--outputsize", help="compact or full; overrides config outputsize")
    parser.add_argument("--api-key", help="Alpha Vantage API key; overrides config api_key/api_key_env")
    parser.add_argument("--api-key-env", help="Environment variable containing the API key; overrides config api_key_env")
    parser.add_argument("--output", default="data/alpha_vantage_history.csv")
    parser.add_argument("--format", default=None, help="csv, parquet, jsonl, or sqlite. Defaults to output extension.")
    parser.add_argument("--table", default="ohlcv", help="SQLite table name when --format sqlite is used.")
    args = parser.parse_args()

    configurator = DataFeedConfigurator()
    source_config = build_source_config(configurator, args)
    output = args.output
    configurator.materialize_source(source_config, output)
    symbol = source_config.get("request", {}).get("symbols", source_config.get("symbols", "<unknown>"))
    print(f"Wrote {symbol} Alpha Vantage history to {output}")


def build_source_config(configurator: DataFeedConfigurator, args: argparse.Namespace) -> dict[str, Any]:
    config = configurator.load_config(args.config)
    sources = config.get("sources", {})
    if args.source not in sources:
        choices = ", ".join(sorted(sources)) or "<none>"
        raise ValueError(f"Unknown source '{args.source}'. Available sources: {choices}")

    source_config = configurator.resolve_source_config(sources[args.source], config.get("providers", {}))
    source_config.setdefault("type", "api_history")
    source_config.setdefault("provider", "alpha_vantage")
    if source_config.get("provider") != "alpha_vantage":
        raise ValueError(f"Source '{args.source}' is provider '{source_config.get('provider')}', expected alpha_vantage")

    _apply_provider_overrides(source_config, args)
    _apply_request_overrides(source_config, args)
    _apply_materialize_overrides(source_config, args)
    return source_config


def _apply_provider_overrides(source_config: dict[str, Any], args: argparse.Namespace) -> None:
    if args.function:
        source_config["history_function"] = args.function
    if args.outputsize:
        source_config["outputsize"] = args.outputsize
    if args.api_key:
        source_config["api_key"] = args.api_key
        source_config.pop("api_key_env", None)
    elif args.api_key_env:
        source_config["api_key_env"] = args.api_key_env


def _apply_request_overrides(source_config: dict[str, Any], args: argparse.Namespace) -> None:
    request = dict(source_config.get("request", {}))

    symbol = args.symbol or request.get("symbols") or source_config.get("symbols") or "IBM"
    interval = args.interval or request.get("timeframe") or source_config.get("interval") or "1d"
    start = args.start or request.get("start") or "2023-01-01"
    end = args.end or request.get("end") or "2025-12-31"

    request.update(
        {
            "symbols": symbol,
            "start": start,
            "end": end,
            "timeframe": interval,
        }
    )
    source_config["request"] = request
    source_config["interval"] = interval


def _apply_materialize_overrides(source_config: dict[str, Any], args: argparse.Namespace) -> None:
    materialize = dict(source_config.get("materialize", {}))
    if args.format:
        materialize["format"] = args.format
    if materialize.get("format") in ("sqlite", "sqlite3", "database", "db"):
        materialize.setdefault("table", args.table)
    source_config["materialize"] = materialize


if __name__ == "__main__":
    main()
