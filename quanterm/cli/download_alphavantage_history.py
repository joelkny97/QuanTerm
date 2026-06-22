"""Download Alpha Vantage historical bars into a local file."""
from __future__ import annotations

import argparse

from quanterm.feeds import DataFeedConfigurator


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="IBM")
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="2025-12-31")
    parser.add_argument("--interval", default="1d")
    parser.add_argument("--function", default="TIME_SERIES_DAILY", help="Alpha Vantage history function")
    parser.add_argument("--outputsize", default="full", help="compact or full")
    parser.add_argument("--api-key", help="Alpha Vantage API key. Prefer --api-key-env for local use.")
    parser.add_argument("--api-key-env", default="ALPHAVANTAGE_API_KEY", help="Environment variable containing the API key")
    parser.add_argument("--output", default="data/alpha_vantage_history.csv")
    parser.add_argument("--format", default=None, help="csv, parquet, jsonl, or sqlite. Defaults to output extension.")
    parser.add_argument("--table", default="ohlcv", help="SQLite table name when --format sqlite is used.")
    args = parser.parse_args()

    materialize = {"format": args.format} if args.format else {}
    if args.format in ("sqlite", "sqlite3", "database", "db"):
        materialize["table"] = args.table

    source_config = {
        "type": "api_history",
        "provider": "alpha_vantage",
        "history_function": args.function,
        "outputsize": args.outputsize,
        "interval": args.interval,
        "mode": "snapshot",
        "timeout": 20,
        "max_retries": 2,
        "backoff_seconds": 2,
        "request": {
            "symbols": args.symbol,
            "start": args.start,
            "end": args.end,
            "timeframe": args.interval,
        },
        "materialize": materialize,
    }
    if args.api_key:
        source_config["api_key"] = args.api_key
    else:
        source_config["api_key_env"] = args.api_key_env

    DataFeedConfigurator().materialize_source(source_config, args.output)
    print(f"Wrote {args.symbol} Alpha Vantage history to {args.output}")


if __name__ == "__main__":
    main()
