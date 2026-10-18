"""quanterm-data: fetch, inspect and adjust daily market data.

  quanterm-data fetch AAPL MSFT --start 2000-01-01 --out data/       cached, chunked history with splits and dividends
  quanterm-data fetch AAPL --adjustment total_return --out aapl.csv  write adjusted prices instead of provider rows
  quanterm-data actions AAPL --start 2000-01-01                      list splits and dividends
  quanterm-data check data/aapl.csv                                  data-quality report for a file (exit 1 on errors)
  quanterm-data adjust data/aapl.csv --adjustment raw --out raw.csv  convert a saved file between price bases
  quanterm-data cache [--clear [SYMBOL]]                             show or clear the local history cache
  quanterm-data fundamentals AAPL [--period FY]                      reported financials by fiscal period
  quanterm-data fundamentals AAPL --daily --start 2015-01-01 --out f.csv   point-in-time series and ratios per session
  quanterm-data events AAPL --types earnings,management_change       earnings releases, 8-K events, filings, dividends, splits

Provider rows keep the provider's prices plus dividend/split fields, so any adjustment
can be derived later. Backtests choose total-return (default), split-adjusted or raw.
US company data comes from SEC EDGAR: set QUANTERM_SEC_USER_AGENT="Your Name you@example.com".
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from quanterm.feeds.adjustments import MODES, prepare_rows, summarize
from quanterm.feeds.quality import assess, clean, repair_ranges


def read_rows(path: Path) -> List[Dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == '.parquet':
        import pyarrow.parquet as pq
        return pq.read_table(path).to_pylist()
    text = path.read_text(encoding='utf-8-sig')
    if suffix == '.json' or text.lstrip().startswith('['):
        return json.loads(text)
    if suffix == '.jsonl' or text.lstrip().startswith('{'):
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return list(csv.DictReader(io.StringIO(text)))


def write_rows(rows: Sequence[Dict[str, Any]], path: Path) -> None:
    from quanterm.storage.export import export_rows
    format = path.suffix.lower().lstrip('.') or 'csv'
    body, _ = export_rows(list(rows), 'jsonl' if format == 'jsonl' else format)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def _print_quality(report: Dict[str, Any], *, out=sys.stdout) -> None:
    stats = report['stats']
    print(f'  {stats.get("rows", 0)} bars {stats.get("first")} → {stats.get("last")}, price basis {stats.get("basis")}, '
          f'{stats.get("dividends", 0)} dividends, {stats.get("splits", 0)} splits', file=out)
    recon = stats.get('reconciliation') or {}
    if recon.get('max_error') is not None:
        print(f'  adjusted-close reconciliation: max error {recon["max_error"]:.2e} over {recon["checked"]} bars', file=out)
    for issue in report['issues']:
        where = f' e.g. {", ".join(issue["sessions"])}' if issue['sessions'] else ''
        print(f'  {issue["severity"].upper():7s} {issue["code"]}: {issue["message"]} ({issue["count"]}){where}', file=out)
    print(f'  {"PASSED" if report["passed"] else "FAILED"}', file=out)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='quanterm-data', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    fetch = commands.add_parser('fetch', help='download daily history (cached)')
    fetch.add_argument('symbols', nargs='+')
    fetch.add_argument('--start', default='2000-01-01')
    fetch.add_argument('--end', default=date.today().isoformat())
    fetch.add_argument('--source', default='yahoo_daily')
    fetch.add_argument('--adjustment', choices=MODES, help='write adjusted prices instead of provider rows')
    fetch.add_argument('--out', type=Path, help='file (one symbol) or directory; default data/<symbol>.csv')
    fetch.add_argument('--format', default='csv', choices=('csv', 'jsonl', 'json', 'parquet'))
    fetch.add_argument('--refresh', action='store_true', help='ignore the cache and refetch')
    actions = commands.add_parser('actions', help='list splits and dividends')
    actions.add_argument('symbol')
    actions.add_argument('--start', default='1970-01-01')
    actions.add_argument('--end', default=date.today().isoformat())
    actions.add_argument('--source', default='yahoo_daily')
    check = commands.add_parser('check', help='data-quality report for a saved file')
    check.add_argument('path', type=Path)
    check.add_argument('--provider', help='price-basis hint, e.g. yahoo_finance or alpha_vantage')
    convert = commands.add_parser('adjust', help='convert a saved file to raw, split or total_return prices')
    convert.add_argument('path', type=Path)
    convert.add_argument('--adjustment', choices=MODES, required=True)
    convert.add_argument('--provider')
    convert.add_argument('--out', type=Path, required=True)
    cache = commands.add_parser('cache', help='show or clear the local history cache')
    cache.add_argument('--clear', nargs='?', const='*', metavar='SYMBOL')
    fundamentals = commands.add_parser('fundamentals', help='company financials (SEC EDGAR, Yahoo fallback)')
    fundamentals.add_argument('symbol')
    fundamentals.add_argument('--period', choices=('Q', 'FY'), default='Q')
    fundamentals.add_argument('--limit', type=int, default=8)
    fundamentals.add_argument('--source', choices=('auto', 'sec', 'yahoo'), default='auto')
    fundamentals.add_argument('--daily', action='store_true', help='point-in-time values and ratios on each trading session')
    fundamentals.add_argument('--start', default='2015-01-01')
    fundamentals.add_argument('--end', default=date.today().isoformat())
    fundamentals.add_argument('--out', type=Path)
    events = commands.add_parser('events', help='corporate events and earnings releases')
    events.add_argument('symbol')
    events.add_argument('--start', default=(date.today().replace(year=date.today().year - 3)).isoformat())
    events.add_argument('--end', default=date.today().isoformat())
    events.add_argument('--types', help='comma-separated event types (default: all except insider_trade)')
    events.add_argument('--out', type=Path)
    args = parser.parse_args(argv)

    if args.command == 'fundamentals':
        return _fundamentals(args)
    if args.command == 'events':
        return _events(args)

    if args.command in ('check', 'adjust'):
        rows = read_rows(args.path)
        if args.command == 'check':
            print(args.path)
            report = assess(rows, provider=args.provider)
            _print_quality(report)
            return 0 if report['passed'] else 1
        symbol = str(rows[0].get('symbol') or args.path.stem).upper()
        rows, _ = clean(rows)
        rows, _ = repair_ranges(rows)
        write_rows(prepare_rows(rows, symbol, args.adjustment, provider=args.provider), args.out)
        print(f'wrote {args.out} ({args.adjustment})')
        return 0

    from quanterm.feeds.history import HistoryService, cache_from_env
    if args.command == 'cache':
        store = cache_from_env()
        if store is None:
            print('history cache is disabled (QUANTERM_HISTORY_CACHE=off)')
            return 0
        if args.clear:
            print(f'removed {store.clear(symbol=None if args.clear == "*" else args.clear.upper())} cached bars')
            return 0
        print(f'cache: {store.path}')
        for entry in store.entries():
            print(f'  {entry["symbol"]:12s} {entry["source"]:14s} {entry["start"]} → {entry["end"]}  {entry["bars"]:6d} bars  fetched {entry["fetched_at"][:19]}')
        return 0

    service = HistoryService()
    if args.command == 'actions':
        data = service.fetch(args.symbol, args.start, args.end, source=args.source)
        found = summarize(data['rows'], provider=args.source)
        print(f'{data["symbol"]} {data["start"]} → {data["end"]}: {found["splits"]} splits, {found["dividends"]} dividends (basis {found["basis"]})')
        for action in found['actions']:
            parts = [f'split {action["split_ratio"]:g}:1' if 'split_ratio' in action else '', f'dividend {action["dividend"]:.4f}' if 'dividend' in action else '']
            print(f'  {action["session"]}  {"  ".join(part for part in parts if part)}')
        return 0

    failed = 0
    for symbol in args.symbols:
        try:
            data = service.fetch(symbol, args.start, args.end, source=args.source, refresh=args.refresh)
        except (ValueError, RuntimeError) as exc:
            print(f'{symbol}: {exc}', file=sys.stderr)
            failed += 1
            continue
        rows = prepare_rows(data['rows'], data['symbol'], args.adjustment, provider=args.source) if args.adjustment else data['rows']
        if args.out and args.out.suffix and len(args.symbols) == 1:
            target = args.out
        else:
            folder = args.out or Path('data')
            target = folder / f'{data["symbol"].lower().replace("^", "").replace("=", "_")}{"-" + args.adjustment if args.adjustment else ""}.{args.format}'
        write_rows(rows, target)
        origin = 'cache' if data['cached'] else 'provider'
        print(f'{data["symbol"]}: wrote {target} ({data["bar_count"]} bars via {origin}{", STALE" if data.get("stale") else ""})')
        _print_quality(data['quality'])
    return 1 if failed else 0


def _fmt(value: Any, unit: str) -> str:
    if value is None:
        return '—'
    if unit.endswith('/shares'):
        return f'{value:,.2f}'
    for size, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M')):
        if abs(value) >= size:
            return f'{value / size:,.2f}{suffix}'
    return f'{value:,.0f}'


def _fundamentals(args: argparse.Namespace) -> int:
    from quanterm.fundamentals import METRICS, FundamentalsService
    service = FundamentalsService()
    if args.daily:
        import pandas as pd
        from quanterm.feeds.history import HistoryService
        rows = HistoryService().fetch(args.symbol, args.start, args.end)['rows']
        index = pd.DatetimeIndex([pd.Timestamp(str(row['timestamp'])[:10], tz='UTC') for row in rows])
        frame = service.daily(args.symbol, index, price_rows=rows, source=args.source)
        frame.index = [stamp.date().isoformat() for stamp in frame.index]
        target = args.out or Path('data') / f'{args.symbol.lower()}-fundamentals.csv'
        target.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(target, index_label='date')
        print(f'{args.symbol.upper()}: wrote {target} ({len(frame)} sessions, {len(frame.columns)} columns, source {frame.attrs.get("source")})')
        latest = frame.dropna(how='all').iloc[-1]
        for column in ('market_cap', 'pe_ttm', 'ps_ttm', 'pb', 'revenue_growth_yoy', 'net_margin'):
            if column in latest and latest[column] == latest[column]:
                print(f'  {column:20s} {latest[column]:,.4g}')
        return 0
    table = service.statements(args.symbol, period=args.period, limit=args.limit, source=args.source)
    print(f'{table["symbol"]} · {table["name"]} · {"quarterly" if args.period == "Q" else "annual"} · {table["source"].upper()} · {table["currency"]}')
    print(f'  {"":24s}' + ''.join(f'{label:>12s}' for label in table['labels']))
    print(f'  {"period end":24s}' + ''.join(f'{end:>12s}' for end in table['ends']))
    print(f'  {"first filed":24s}' + ''.join(f'{(filed or "—"):>12s}' for filed in table['filed']))
    for key, values in table['metrics'].items():
        metric = METRICS[key]
        marks = table['derived'][key]
        print(f'  {metric.label:24s}' + ''.join(f'{_fmt(value, metric.unit) + ("*" if mark else ""):>12s}' for value, mark in zip(values, marks)))
    print('  * derived (fiscal year minus nine-month YTD)')
    for note in table['notes']:
        print(f'  note: {note}')
    return 0


def _events(args: argparse.Namespace) -> int:
    from quanterm.events import EventsService
    types = [kind.strip() for kind in args.types.split(',')] if args.types else None
    result = EventsService().events(args.symbol, args.start, args.end, types=types)
    if args.out:
        write_rows([{key: (','.join(value) if isinstance(value, list) else value) for key, value in event.items()} for event in result['events']] or [{}], args.out)
        print(f'wrote {args.out}')
    print(f'{result["symbol"]} · {result["name"]} · {result["count"]} events {args.start} → {args.end}')
    for event in result['events']:
        extra = ''
        if event['type'] == 'earnings' and event.get('eps_reported') is not None:
            extra = f'  EPS {event["eps_reported"]:.2f}' + (f' vs est {event["eps_estimate"]:.2f} ({event["surprise_pct"]:+.1f}%)' if event.get('eps_estimate') is not None and event.get('surprise_pct') is not None else '')
        print(f'  {event["session"]}  {event["timing"]:12s} {event["type"]:18s} {event["label"]}{extra}')
    if result.get('upcoming'):
        print(f'  next earnings: {result["upcoming"]["date"]}')
    for note in result['notes']:
        print(f'  note: {note}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
