"""Run the same research workflow on a file or configured provider."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional, Sequence

from quanterm.feeds import DataFeedConfigurator, FileDataFeed
from quanterm.strategies import STRATEGIES
from quanterm.research import ResearchConfig, research_backtest


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--input", help="CSV, JSONL or Parquet OHLCV file")
    inputs.add_argument("--config", help="Existing data-source YAML")
    parser.add_argument("--source")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--strategy", choices=STRATEGIES, default="moving_average")
    parser.add_argument("--fast", type=int, default=20)
    parser.add_argument("--slow", type=int, default=50)
    parser.add_argument("--lookback", type=int, default=20)
    parser.add_argument("--bollinger-entry", type=float, default=2.0)
    parser.add_argument("--bollinger-exit", type=float, default=0.0)
    parser.add_argument("--rsi-entry", type=float, default=30.0)
    parser.add_argument("--rsi-exit", type=float, default=70.0)
    parser.add_argument("--initial-cash", type=float, default=10000)
    parser.add_argument("--commission-bps", type=float, default=0)
    parser.add_argument("--slippage-bps", type=float, default=0)
    parser.add_argument("--max-weight", type=float, default=1)
    parser.add_argument("--periods-per-year", type=int, default=252)
    parser.add_argument("--risk-free-per-period", type=float, default=0)
    parser.add_argument("--exchange-timezone", default="America/New_York")
    parser.add_argument("--allow-short", action="store_true", help="let negative target weights open short positions")
    parser.add_argument("--borrow-bps", type=float, default=0.0, help="annual borrow cost on short market value (basis points)")
    parser.add_argument("--adjustment", choices=("total_return", "split", "raw"), default="total_return",
                        help="price basis: total-return (default), split-adjusted, or as-traded with split/dividend accounting")
    parser.add_argument("--output", type=Path, help="Full JSON report (otherwise stdout)")
    parser.add_argument("--strategy-definition", type=Path, help="Declarative strategy JSON file")
    args = parser.parse_args(argv)
    if args.input and any((args.start, args.end, args.source)):
        parser.error("--start, --end and --source apply to --config; filter file rows explicitly")
    try:
        args.strategy_definition = json.loads(args.strategy_definition.read_text()) if args.strategy_definition else None
        args.strategy_id = None
        config = ResearchConfig(**{name: getattr(args, name) for name in ResearchConfig.__dataclass_fields__})
        if args.config:
            manager = DataFeedConfigurator().build_data_manager(args.config)
            dataset = manager.get_ohlcv(
                symbols=args.symbol, start=args.start, end=args.end,
                source=args.source, timeframe="1d", adjusted=False,
            )
            if not dataset.report.passed:
                raise ValueError("provider data failed quality checks")
            rows = dataset.rows
            source = dataset.request.source or "configured_provider"
        else:
            rows = FileDataFeed(args.input)
            source = str(args.input)
        report = research_backtest(rows, config, source=source)
        encoded = json.dumps(report, indent=2, allow_nan=False)
        if args.output:
            args.output.write_text(encoded + "\n")
            print(f"Wrote backtest to {args.output}")
        else:
            print(encoded)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
