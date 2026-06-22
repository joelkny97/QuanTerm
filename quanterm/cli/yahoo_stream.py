"""Debug Yahoo Finance websocket stream messages."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from quanterm.feeds.config import DataFeedConfigurator


async def run(config_path: str, source: str, symbols: str | None, count: int | None) -> None:
    configurator = DataFeedConfigurator()
    config = configurator.load_config(config_path)
    sources = config.get("sources", {})
    if source not in sources:
        choices = ", ".join(sorted(sources)) or "<none>"
        raise ValueError(f"Unknown source '{source}'. Available sources: {choices}")

    source_config = dict(sources[source])
    if symbols is not None:
        source_config["symbols"] = symbols
    if count is not None:
        source_config["max_messages"] = count

    feed = configurator.build_feed(source_config)
    async for message in feed:
        print(message)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(Path("configs") / "data_sources.yaml"), help="Feed config file")
    parser.add_argument("--source", default="market_stream", help="Websocket source name in the config")
    parser.add_argument("--symbols", help="Comma-separated symbols; overrides the config source")
    parser.add_argument("--count", type=int, help="Number of websocket messages to print; overrides the config source")
    args = parser.parse_args()
    asyncio.run(run(args.config, args.source, args.symbols, args.count))


if __name__ == "__main__":
    main()
