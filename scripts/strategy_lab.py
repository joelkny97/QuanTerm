"""Evaluate an SDK strategy the way you would before trusting it.

  .venv/bin/python scripts/strategy_lab.py pullback_in_trend:PullbackInTrend data/msft.csv \
      --split 2025-01-01 --grid '{"entry_rsi": [10, 20, 30], "exit_rsi": [55, 70, 85]}'

Steps: (1) baseline vs buy-and-hold, (2) cost sensitivity, (3) parameter sweep scored
on the in-sample period only, (4) the in-sample winner on the held-out period, and
(5) the same parameters on every other input file. Inputs are daily CSV, JSON or JSON-lines
history, e.g. from `quanterm-data fetch AAPL --start 2005-01-01`. Dividends and splits are
handled by --adjustment (total-return prices by default).
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import warnings
from pathlib import Path

import numpy as np

from quanterm.cli.data import read_rows
from quanterm.research import ResearchConfig, research_backtest

warnings.filterwarnings('ignore', category=RuntimeWarning)


def load(path: str) -> list[dict]:
    return read_rows(Path(path))


def segment(report: dict, start: str | None, end: str | None, key: str = 'equity') -> dict:
    stamps = report['curves']['timestamps']
    equity = np.array([value for stamp, value in zip(stamps, report['curves'][key]) if (not start or stamp >= start) and (not end or stamp < end)], dtype=float)
    if equity.size < 3:
        return {'return': None, 'sharpe': None, 'max_dd': None}
    returns = np.diff(equity) / equity[:-1]
    sd = returns.std(ddof=1)
    return {'return': equity[-1] / equity[0] - 1, 'sharpe': returns.mean() / sd * math.sqrt(252) if sd > 0 else None,
            'max_dd': float((1 - equity / np.maximum.accumulate(equity)).max())}


ADJUSTMENT = 'total_return'


def run(strategy: str, rows: list, symbol: str, params: dict, bps: float) -> dict:
    definition = {'kind': 'custom', 'key': strategy, 'params': params}
    return research_backtest(rows, ResearchConfig(symbol, strategy_definition=definition, commission_bps=bps, slippage_bps=bps, adjustment=ADJUSTMENT))


def fmt(value, pct=True) -> str:
    return '      —' if value is None else f'{value:7.1%}' if pct else f'{value:7.2f}'


def line(label: str, stats: dict) -> str:
    return f'  {label:34s} return {fmt(stats["return"])}  sharpe {fmt(stats["sharpe"], False)}  maxDD {fmt(stats["max_dd"])}'


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('strategy', help='module:Class in user_strategies/')
    parser.add_argument('inputs', nargs='+', help='daily history files; the first is the research instrument')
    parser.add_argument('--params', default='{}', help='JSON base parameters')
    parser.add_argument('--grid', default='{}', help='JSON {param: [values]} to sweep in-sample')
    parser.add_argument('--split', help='YYYY-MM-DD: sweep before this date, hold out from it')
    parser.add_argument('--bps', type=float, default=5.0, help='commission and slippage, each in basis points')
    parser.add_argument('--adjustment', default='total_return', choices=('total_return', 'split', 'raw'),
                        help='total-return prices (default), price-only, or as-traded with split/dividend accounting')
    args = parser.parse_args()
    global ADJUSTMENT
    ADJUSTMENT = args.adjustment
    base, grid = json.loads(args.params), json.loads(args.grid)
    datasets = [(rows[0]['symbol'], rows) for rows in map(load, args.inputs)]
    symbol, rows = datasets[0]
    start, end = rows[0]['timestamp'][:10], rows[-1]['timestamp'][:10]
    print(f'{args.strategy} on {symbol} {start} → {end} ({len(rows)} bars), costs {args.bps:g}+{args.bps:g} bps, {args.adjustment} prices')

    report = run(args.strategy, rows, symbol, base, args.bps)
    print('\n1. Baseline')
    print(line('strategy', segment(report, None, None)))
    print(line('buy and hold', segment(report, None, None, 'benchmark_equity')))
    print(f'  {len(report["fills"])} fills, fees {report["metrics"]["fees_paid"]:.0f} on {report["manifest"]["config"]["initial_cash"]:.0f} starting cash')

    print('\n2. Cost sensitivity (does the edge survive realistic friction?)')
    for bps in (0.0, args.bps, args.bps * 4):
        print(line(f'{bps:g}+{bps:g} bps', segment(run(args.strategy, rows, symbol, base, bps), None, None)))

    best = base
    if grid:
        names = list(grid)
        print(f'\n3. Sweep {", ".join(names)} on {start} → {args.split or end} (scored by in-sample Sharpe)')
        results = []
        for combo in itertools.product(*(grid[name] for name in names)):
            params = {**base, **dict(zip(names, combo))}
            trial = run(args.strategy, rows, symbol, params, args.bps)
            results.append((params, segment(trial, None, args.split), segment(trial, args.split, None) if args.split else None))
        results.sort(key=lambda item: -(item[1]['sharpe'] if item[1]['sharpe'] is not None else -1e9))
        for params, ins, _ in results:
            print(line(json.dumps({name: params[name] for name in names}), ins))
        best = results[0][0]
        sharpes = [ins['sharpe'] for _, ins, _ in results if ins['sharpe'] is not None]
        if sharpes:
            print(f'  in-sample Sharpe spread across the grid: {min(sharpes):.2f} … {max(sharpes):.2f} (a smooth surface beats one lucky cell)')
        if args.split:
            print(f'\n4. Held-out period {args.split} → {end}, never seen by the sweep')
            print(line(f'in-sample winner', results[0][2]))
            print(line('median grid cell', sorted(results, key=lambda r: r[2]['sharpe'] or -1e9)[len(results) // 2][2]))
            print(line('buy and hold', segment(report, args.split, None, 'benchmark_equity')))

    if len(datasets) > 1:
        print(f'\n5. Other instruments with {json.dumps(best)}')
        for other, other_rows in datasets[1:]:
            trial = run(args.strategy, other_rows, other, best, args.bps)
            print(line(f'{other} strategy', segment(trial, None, None)))
            print(line(f'{other} buy and hold', segment(trial, None, None, 'benchmark_equity')))


if __name__ == '__main__':
    main()
