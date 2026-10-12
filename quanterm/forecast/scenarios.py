"""Stress tests: replay historical crises through a strategy, and shock the paper portfolio."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Dict, Optional

import numpy as np
import pandas as pd

from quanterm.research.diagnostics import clean

EPISODES = {
    'dotcom': {'label': 'Dot-com bust', 'start': '2000-03-24', 'end': '2002-10-09'},
    'gfc': {'label': 'Global financial crisis', 'start': '2007-10-09', 'end': '2009-03-09'},
    'euro_debt': {'label': 'Euro debt / US downgrade', 'start': '2011-04-29', 'end': '2011-10-03'},
    'taper': {'label': 'Taper tantrum', 'start': '2013-05-21', 'end': '2013-06-24'},
    'q4_2018': {'label': 'Q4 2018 sell-off', 'start': '2018-09-20', 'end': '2018-12-24'},
    'covid': {'label': 'COVID crash', 'start': '2020-02-19', 'end': '2020-03-23'},
    'rates_2022': {'label': '2022 rate shock', 'start': '2022-01-03', 'end': '2022-10-12'},
}
WARMUP_DAYS = 400
ASSET_CLASSES = ('stock', 'etf', 'crypto', 'option')


def validate_replay(spec: Any) -> Dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError('expected scenario settings')
    episodes = spec.get('episodes') or list(EPISODES)
    if not isinstance(episodes, list) or not episodes or set(episodes) - set(EPISODES):
        raise ValueError(f'episodes must come from {", ".join(EPISODES)}')
    from quanterm.core.instruments import validate_symbol
    return {'symbol': validate_symbol(spec.get('symbol')), 'episodes': episodes, 'config': spec.get('config') or {}}


def replay(spec: Dict[str, Any], *, config_builder: Callable[[Dict[str, Any], str], Any], fetch: Callable[[str, str, str], Dict[str, Any]],
           progress: Callable[[float, str], None] = lambda *_: None) -> Dict[str, Any]:
    """Run the strategy over each crisis window (with warm-up history before it) and compare with buy & hold."""
    from quanterm.research import research_backtest
    results = []
    for index, key in enumerate(spec['episodes']):
        episode = EPISODES[key]
        progress(0.1 + 0.8 * index / len(spec['episodes']), episode['label'])
        start = (date.fromisoformat(episode['start']) - timedelta(days=WARMUP_DAYS)).isoformat()
        row = {'episode': key, 'label': episode['label'], 'start': episode['start'], 'end': episode['end']}
        try:
            data = fetch(spec['symbol'], start, episode['end'])
            rows = data['rows'][-2000:]
            report = research_backtest(rows, config_builder(spec['config'], spec['symbol']), source='scenario_replay')
        except Exception as exc:
            results.append({**row, 'available': False, 'reason': str(exc)[:200] if isinstance(exc, ValueError) else 'history unavailable for this window'})
            continue
        stamps = [s[:10] for s in report['curves']['timestamps']]
        inside = [i for i, s in enumerate(stamps) if episode['start'] <= s <= episode['end']]
        if len(inside) < 2:
            results.append({**row, 'available': False, 'reason': f'no {spec["symbol"]} bars inside this window'})
            continue
        first, last = inside[0], inside[-1]
        equity, bench = np.asarray(report['curves']['equity'], float), np.asarray(report['curves']['benchmark_equity'], float)
        window, bench_window = equity[first:last + 1], bench[first:last + 1]
        dd = lambda curve: float((1 - curve / np.maximum.accumulate(curve)).max())
        results.append({**row, 'available': True, 'strategy_return': clean(window[-1] / window[0] - 1), 'benchmark_return': clean(bench_window[-1] / bench_window[0] - 1),
                        'strategy_drawdown': clean(dd(window)), 'benchmark_drawdown': clean(dd(bench_window)), 'bars': len(window),
                        'curve': {'timestamps': stamps[first:last + 1], 'strategy': [clean(v / window[0]) for v in window], 'benchmark': [clean(v / bench_window[0]) for v in bench_window]}})
    return {'kind': 'scenario_replay', 'symbol': spec['symbol'], 'episodes': results,
            'assumptions': ['Each window is backtested with up to ~13 months of prior history for indicator warm-up, using the same costs and next-open fills.',
                            'Episodes before an instrument existed are reported as unavailable.']}


def validate_shock(spec: Any) -> Dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError('expected shock settings')
    mode = spec.get('mode', 'asset_class')
    if mode not in ('asset_class', 'beta'):
        raise ValueError('mode must be asset_class or beta')
    if mode == 'asset_class':
        shocks = spec.get('shocks') or {}
        if not isinstance(shocks, dict) or set(shocks) - set(ASSET_CLASSES) or any(not isinstance(v, (int, float)) or not -1 <= v <= 5 for v in shocks.values()):
            raise ValueError('asset-class shocks are returns between -100% and +500%')
        return {'mode': mode, 'shocks': {k: float(v) for k, v in shocks.items()}}
    shock = spec.get('benchmark_shock', -0.2)
    if not isinstance(shock, (int, float)) or not -1 <= shock <= 1:
        raise ValueError('benchmark_shock must be between -100% and +100%')
    from quanterm.core.instruments import validate_symbol
    return {'mode': mode, 'benchmark': validate_symbol(spec.get('benchmark', 'SPY')), 'benchmark_shock': float(shock)}


def portfolio_shock(summary: Dict[str, Any], spec: Dict[str, Any], *, betas: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Instantaneous P&L of every held position under the shock. Options use their underlying's shock without convexity."""
    rows, total = [], 0.0
    for position in summary['positions']:
        value = float(position['market_value'])
        if spec['mode'] == 'asset_class':
            shock = spec['shocks'].get(position['kind'], 0.0)
            basis = position['kind']
        else:
            beta = (betas or {}).get(position['symbol'])
            shock = spec['benchmark_shock'] * beta if beta is not None else None
            basis = f'β {beta:.2f}' if beta is not None else 'no beta estimate'
        pnl = value * shock if shock is not None else None
        total += pnl or 0.0
        rows.append({'book': position['book'], 'symbol': position['symbol'], 'kind': position['kind'], 'market_value': clean(value),
                     'shock': clean(shock), 'pnl': clean(pnl), 'basis': basis})
    equity = float(summary['totals']['equity'])
    return {'kind': 'portfolio_shock', 'mode': spec['mode'], 'rows': rows, 'total_pnl': clean(total), 'equity': clean(equity),
            'equity_after': clean(equity + total), 'equity_change': clean(total / equity) if equity else None,
            'assumptions': ['Shocks apply instantly to current market values; cash is unchanged.',
                            'Beta mode scales a benchmark move by each position\'s 1-year daily beta; option convexity and correlation changes are ignored.']}


def estimate_betas(symbols: list, benchmark: str, fetch: Callable[[str, str, str], Dict[str, Any]]) -> Dict[str, float]:
    end = date.today().isoformat()
    start = (date.today() - timedelta(days=400)).isoformat()
    def returns(symbol):
        rows = fetch(symbol, start, end)['rows']
        series = pd.Series([r['close'] for r in rows], index=[r['timestamp'][:10] for r in rows], dtype=float)
        return series.pct_change().dropna()
    base = returns(benchmark)
    betas = {}
    for symbol in symbols:
        try:
            joined = pd.concat([returns(symbol), base], axis=1, join='inner').dropna()
            if len(joined) > 60 and joined.iloc[:, 1].var() > 0:
                betas[symbol] = float(joined.cov().iloc[0, 1] / joined.iloc[:, 1].var())
        except Exception:
            continue
    return betas
