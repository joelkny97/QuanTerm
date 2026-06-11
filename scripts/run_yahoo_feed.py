"""Small runnable placeholder to demo QuoteApiDataFeed usage.

Usage:
    python scripts/run_yahoo_feed.py --symbols AAPL,MSFT --count 5

This script uses sync polling by default. For async polling install `aiohttp` and pass --async.
"""
from __future__ import annotations

import argparse
import time
import asyncio
from typing import List

try:
    from quanterm.feeds.api import QuoteApiDataFeed
except Exception as e:
    print("Unable to import QuoteApiDataFeed from quanterm.feeds.api:", e)
    raise


def run_sync(symbols: List[str], count: int, interval: float):
    feed = QuoteApiDataFeed(symbols, poll_interval=interval, use_async=False, mode="poll")
    try:
        for i, event in enumerate(feed):
            print(event)
            if i + 1 >= count:
                break
    finally:
        feed.close()


async def run_async(symbols: List[str], count: int, interval: float):
    feed = QuoteApiDataFeed(symbols, poll_interval=interval, use_async=True, mode="poll")
    i = 0
    try:
        async for event in feed:
            print(event)
            i += 1
            if i >= count:
                break
    finally:
        feed.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="AAPL", help="Comma-separated symbols")
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--interval", type=float, default=2.0)
    p.add_argument("--async", action="store_true")
    args = p.parse_args()
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]

    if args:
        asyncio.run(run_async(symbols, args.count, args.interval))
    else:
        run_sync(symbols, args.count, args.interval)


if __name__ == "__main__":
    main()
