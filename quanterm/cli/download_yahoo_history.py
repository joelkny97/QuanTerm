"""Download Yahoo Finance historical bars into a local file."""
from __future__ import annotations

import argparse
from typing import Optional, Sequence

from quanterm.feeds import DataFeedConfigurator


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="ORCL")
    parser.add_argument("--start", default="2023-01-01")
    parser.add_argument("--end", default="2025-12-31")
    parser.add_argument("--interval", default="1d")
    parser.add_argument("--output", default="data/yahoo_history.csv")
    parser.add_argument("--format", default=None, help="csv, parquet, jsonl, or sqlite. Defaults to output extension.")
    parser.add_argument("--table", default="ohlcv", help="SQLite table name when --format sqlite is used.")
    args = parser.parse_args(argv)

    materialize = {"format": args.format} if args.format else {}
    if args.format in ("sqlite", "sqlite3", "database", "db"):
        materialize["table"] = args.table

    source_config = {
        "type": "api_history",
        "provider": "yahoo_finance",
        "base_url": "https://query1.finance.yahoo.com",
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

    DataFeedConfigurator().materialize_source(source_config, args.output)
    print(f"Wrote {args.symbol} Yahoo history to {args.output}")


if __name__ == "__main__":
    main()
