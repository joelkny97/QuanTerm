"""Download Yahoo Finance options chains into a local file."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from quanterm.feeds import DataFeedConfigurator


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(Path("configs") / "data_sources.yaml"), help="Feed config file")
    parser.add_argument("--source", default="yahoo_options", help="Options source name in the config")
    parser.add_argument("--symbol", help="Symbol to download; overrides config symbols")
    parser.add_argument("--expiration", help="Option expiration date, e.g. 2026-06-22; overrides config expiration")
    parser.add_argument("--output", default="data/yahoo_options.csv")
    parser.add_argument("--format", default=None, help="csv, parquet, jsonl, or sqlite. Defaults to output extension.")
    parser.add_argument("--table", default="options", help="SQLite table name when --format sqlite is used.")
    args = parser.parse_args()

    configurator = DataFeedConfigurator()
    source_config = build_source_config(configurator, args)
    configurator.materialize_source(source_config, args.output)
    symbol = source_config.get("symbols", "<unknown>")
    expiration = source_config.get("expiration", source_config.get("date", "<default>"))
    print(f"Wrote {symbol} Yahoo options for {expiration} to {args.output}")


def build_source_config(configurator: DataFeedConfigurator, args: argparse.Namespace) -> dict[str, Any]:
    config = configurator.load_config(args.config)
    sources = config.get("sources", {})
    if args.source not in sources:
        choices = ", ".join(sorted(sources)) or "<none>"
        raise ValueError(f"Unknown source '{args.source}'. Available sources: {choices}")

    source_config = configurator.resolve_source_config(sources[args.source], config.get("providers", {}))
    source_config.setdefault("type", "api_options")
    source_config.setdefault("provider", "yahoo_finance")
    if source_config.get("provider") != "yahoo_finance":
        raise ValueError(f"Source '{args.source}' is provider '{source_config.get('provider')}', expected yahoo_finance")

    _apply_request_overrides(source_config, args)
    _apply_materialize_overrides(source_config, args)
    return source_config


def _apply_request_overrides(source_config: dict[str, Any], args: argparse.Namespace) -> None:
    if args.symbol:
        source_config["symbols"] = args.symbol
    else:
        source_config.setdefault("symbols", "AAPL")

    if args.expiration:
        source_config["expiration"] = args.expiration
        source_config.pop("date", None)
    elif "expiration" not in source_config and "date" not in source_config:
        source_config["expiration"] = "2026-06-22"


def _apply_materialize_overrides(source_config: dict[str, Any], args: argparse.Namespace) -> None:
    materialize = dict(source_config.get("materialize", {}))
    if args.format:
        materialize["format"] = args.format
    if materialize.get("format") in ("sqlite", "sqlite3", "database", "db"):
        materialize.setdefault("table", args.table)
    source_config["materialize"] = materialize


if __name__ == "__main__":
    main()
