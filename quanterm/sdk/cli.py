"""quanterm-sdk: scaffold, list and check local strategy modules.

  quanterm-sdk new my_strategy      create user_strategies/my_strategy.py from a template
  quanterm-sdk list                 show discovered strategies and load errors
  quanterm-sdk check module:Class   run the contract checks (exit code 1 on failure)
"""
from __future__ import annotations

import argparse
import json
import re
import sys

TEMPLATE = '''"""{title} — a QuanTerm SDK strategy. Run `quanterm-sdk check {stem}:{cls}` after editing."""
from dataclasses import dataclass

import pandas as pd

from quanterm.sdk import Panel, Strategy


class {cls}(Strategy):
    name = "{title}"
    description = "Long when the fast average is above the slow average and volatility is contained."

    @dataclass
    class Params:
        fast: int = 20
        slow: int = 100
        vol_window: int = 20
        max_vol: float = 0.40

    def features(self, panel: Panel):
        close = panel.close()
        p = self.params
        return {{
            "trend": close.rolling(p.fast).mean() / close.rolling(p.slow).mean() - 1,
            "vol": close.pct_change().rolling(p.vol_window).std() * 252 ** 0.5,
        }}

    def signals(self, panel: Panel) -> pd.Series:
        f = self.features(panel)
        long = (f["trend"] > 0) & (f["vol"] < self.params.max_vol)
        # Undefined until every window has warmed up.
        return long.astype(float).where(f["trend"].notna() & f["vol"].notna())
'''


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='quanterm-sdk', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    new = commands.add_parser('new', help='scaffold a strategy module')
    new.add_argument('name')
    commands.add_parser('list', help='list discovered strategies')
    check = commands.add_parser('check', help='run contract checks')
    check.add_argument('key')
    check.add_argument('--params', default='{}', help='JSON object of parameter overrides')
    args = parser.parse_args(argv)

    from . import loader
    if args.command == 'new':
        stem = re.sub(r'[^a-z0-9_]', '_', args.name.lower()).strip('_') or 'strategy'
        folder = loader.strategy_path()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{stem}.py'
        if path.exists():
            print(f'{path} already exists', file=sys.stderr)
            return 1
        cls = ''.join(part.capitalize() for part in stem.split('_')) or 'MyStrategy'
        path.write_text(TEMPLATE.format(title=args.name.replace('_', ' ').title(), stem=stem, cls=cls))
        print(f'created {path}\nnext: quanterm-sdk check {stem}:{cls}')
        return 0
    if args.command == 'list':
        found = loader.discover(reload=True)
        print(f'strategy folder: {found["path"]}')
        for key, info in found['strategies'].items():
            print(f'  {key:40s} {info["cls"].name or info["cls"].__name__}')
        for name, error in found['errors'].items():
            print(f'  ! {name}: {error.strip().splitlines()[-1]}')
        return 0
    from .check import check as run_check
    report = run_check(loader.get(args.key), json.loads(args.params))
    for item in report['checks']:
        print(f'  {"PASS" if item["passed"] else "FAIL"}  {item["name"]:14s} {item["detail"]}')
    print('passed' if report['passed'] else 'failed')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
