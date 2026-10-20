"""Contract checks for SDK strategies on synthetic data: shape, range, determinism, causality and speed."""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from . import Context, Panel, Strategy

TIME_LIMIT = 20.0


def synthetic_panel(symbols: list[str], bars: int = 600, seed: int = 11) -> Panel:
    rng = np.random.default_rng(seed)
    index = pd.bdate_range('2020-01-01', periods=bars, tz='UTC')
    frames = {}
    for offset, symbol in enumerate(symbols):
        close = 100 * np.exp(np.cumsum(rng.normal(0.0003 * (offset + 1), 0.012, bars)))
        frames[symbol] = pd.DataFrame({'open': close * (1 + rng.normal(0, 0.002, bars)), 'high': close * 1.01, 'low': close * 0.99, 'close': close,
                                       'volume': rng.integers(1_000, 10_000, bars).astype(float)}, index=index)
    return Panel(frames, symbols[0])


def synthetic_context() -> Context:
    """Offline stand-ins for company data, so the contract check never touches the network.

    Fundamentals step once a quarter (filed ~35 sessions after quarter end); earnings
    releases fall every 63 sessions, after the close.
    """
    base = Context.default()

    def fundamentals(symbol: str, index: pd.DatetimeIndex, metrics=None) -> pd.DataFrame:
        index = pd.DatetimeIndex(index)
        step = np.arange(len(index)) // 63
        growth = 1.02 ** step
        frame = pd.DataFrame({'revenue_ttm': 4e10 * growth, 'net_income_ttm': 8e9 * growth, 'eps_diluted_ttm': 2.0 * growth,
                              'equity': 5e10 + 1e9 * step, 'shares_outstanding': 4e9, 'total_liabilities': 6e10}, index=index)
        frame['market_cap'] = 0.0  # prices are synthetic; use ratios relative to the panel's own close
        frame['pe_ttm'] = frame['eps_diluted_ttm'].rdiv(1.0) * 100
        frame['revenue_growth_yoy'] = 1.02 ** 4 - 1
        return frame

    def events(symbol: str, index: pd.DatetimeIndex, types=('earnings',)) -> pd.DataFrame:
        index = pd.DatetimeIndex(index)
        sessions = index[35::63]
        return pd.DataFrame({'session': [day.date().isoformat() for day in sessions], 'type': 'earnings', 'timing': 'after_close',
                             'eps_reported': 2.0, 'surprise': np.where(np.arange(len(sessions)) % 2 == 0, 0.05, -0.05)})

    def options(symbol: str, index: pd.DatetimeIndex, metrics=None) -> pd.DataFrame:
        index = pd.DatetimeIndex(index)
        wave = np.sin(np.arange(len(index)) / 20)
        return pd.DataFrame({'atm_iv_30': 0.25 + 0.05 * wave, 'skew_25d': 0.04 + 0.01 * wave, 'put_call_volume': 0.8 + 0.2 * wave, 'iv_rv_spread': 0.02 * wave}, index=index)

    def news(symbol: str, index: pd.DatetimeIndex, metrics=None) -> pd.DataFrame:
        index = pd.DatetimeIndex(index)
        step = np.arange(len(index))
        return pd.DataFrame({'mentions': 10 + step % 7, 'sentiment': np.sin(step / 15) * 0.3, 'bullish_share': 0.5 + np.sin(step / 25) * 0.2,
                             'buzz': 1 + np.sin(step / 10) * 0.5}, index=index)

    base.fundamentals, base.events, base.options, base.news = fundamentals, events, options, news
    return base


def run(strategy: Strategy, panel: Panel) -> pd.Series:
    strategy.fit(panel)
    result = strategy.signals(panel)
    if not isinstance(result, pd.Series):
        raise TypeError(f'signals must return a pandas Series, got {type(result).__name__}')
    return result


def check_portfolio(strategy_cls: type, params: Optional[Dict[str, Any]] = None, *, bars: int = 600, names: int = 6) -> Dict[str, Any]:
    """Contract checks for PortfolioStrategy modules on a synthetic universe."""
    checks: list[Dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str = '') -> bool:
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})
        return passed

    try:
        built = strategy_cls.build_params(params)
        record('parameters', True, f'{len(strategy_cls.param_schema())} typed parameters')
    except Exception as exc:
        record('parameters', False, str(exc))
        return {'passed': False, 'checks': checks}
    universe = [f'SYN{i}' for i in range(names)]
    panel = synthetic_panel(universe, bars)
    run_weights = lambda frames: strategy_cls(strategy_cls.build_params(params), ctx=synthetic_context()).weights(Panel(frames, universe[0]))
    started = time.perf_counter()
    try:
        full = run_weights(panel.frames)
    except Exception as exc:
        record('runs', False, f'{type(exc).__name__}: {exc}')
        return {'passed': False, 'checks': checks}
    record('runs', True, f'{(time.perf_counter() - started) * 1000:.0f} ms on {names} names × {bars} bars')
    shaped = isinstance(full, pd.DataFrame) and set(full.columns) <= set(universe) and full.index.isin(panel.index).all()
    record('shape', shaped, 'DataFrame of sessions × universe symbols' if shaped else 'return a DataFrame indexed by session with universe symbols as columns')
    if not shaped:
        return {'passed': False, 'checks': checks}
    values = full.to_numpy(dtype=float)
    finite = values[np.isfinite(values)]
    lowest = -1.0 if getattr(strategy_cls, 'allow_short', False) else 0.0
    record('range', finite.size > 0 and finite.min() >= lowest and finite.max() <= 1, f'{finite.size} weights in [{finite.min():.3f}, {finite.max():.3f}]' if finite.size else 'no weights')
    again = run_weights(panel.frames)
    record('deterministic', full.equals(again), 'identical on a second run' if full.equals(again) else 'results differ between runs')
    leaks = []
    for cut in (bars // 3, bars // 2, (3 * bars) // 4):
        end = panel.index[cut]
        prefix = run_weights({symbol: frame[frame.index <= end] for symbol, frame in panel.frames.items()})
        if not np.allclose(prefix.reindex(index=full.index[full.index <= end], columns=full.columns).to_numpy(dtype=float),
                           full[full.index <= end].to_numpy(dtype=float), equal_nan=True):
            leaks.append(str(cut))
    record('no lookahead', not leaks, 'past weights are unaffected by future bars' if not leaks else f'weights change when bars after these cuts are added: {", ".join(leaks)}')
    return {'passed': all(item['passed'] for item in checks), 'checks': checks}


def check(strategy_cls: type, params: Optional[Dict[str, Any]] = None, *, bars: int = 600) -> Dict[str, Any]:
    if getattr(strategy_cls, 'kind', 'single') == 'portfolio':
        return check_portfolio(strategy_cls, params, bars=bars)
    checks: list[Dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str = '') -> bool:
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})
        return passed

    try:
        instance = strategy_cls(strategy_cls.build_params(params), ctx=synthetic_context())
        record('parameters', True, f'{len(strategy_cls.param_schema())} typed parameters')
    except Exception as exc:
        record('parameters', False, str(exc))
        return {'passed': False, 'checks': checks}
    panel = synthetic_panel(['PRIMARY', *strategy_cls.universe], bars)
    started = time.perf_counter()
    try:
        full = run(instance, panel)
    except Exception as exc:
        record('runs', False, f'{type(exc).__name__}: {exc}')
        return {'passed': False, 'checks': checks}
    elapsed = time.perf_counter() - started
    record('runs', True, f'{elapsed * 1000:.0f} ms on {bars} bars')
    aligned = full.reindex(panel.index)
    record('index', full.index.isin(panel.index).all() and len(full) > 0, 'indexed by the primary instrument dates' if full.index.isin(panel.index).all() else 'index contains dates outside the panel')
    values = aligned.dropna().to_numpy(dtype=float)
    lowest = -1.0 if getattr(strategy_cls, 'allow_short', False) else 0.0
    record('range', values.size > 0 and np.isfinite(values).all() and values.min() >= lowest and values.max() <= 1,
           (f'{values.size} weights in [{values.min():.3f}, {values.max():.3f}]' + ('' if values.min() >= lowest else ' (set allow_short = True to emit negative weights)'))
           if values.size else 'no non-missing weights')
    try:
        again = run(strategy_cls(strategy_cls.build_params(params), ctx=synthetic_context()), panel).reindex(panel.index)
        record('deterministic', aligned.equals(again), 'identical on a second run' if aligned.equals(again) else 'results differ between runs (seed any randomness)')
    except Exception as exc:
        record('deterministic', False, str(exc))
    # Causality: replacing everything after a cut with different prices must not change earlier weights.
    leaks = []
    for cut in (bars // 3, bars // 2, (3 * bars) // 4):
        end = panel.index[cut]
        shuffled = {}
        rng = np.random.default_rng(cut)
        for symbol, frame in panel.frames.items():
            future = frame[frame.index > end]
            shocked = future.copy()
            shocked[['open', 'high', 'low', 'close']] = future[['open', 'high', 'low', 'close']].to_numpy() * rng.uniform(0.5, 1.5, (len(future), 1))
            shuffled[symbol] = pd.concat([frame[frame.index <= end], shocked])
        try:
            altered = run(strategy_cls(strategy_cls.build_params(params), ctx=synthetic_context()), Panel(shuffled, panel.primary)).reindex(panel.index)
        except Exception as exc:
            leaks.append(f'cut {cut}: {exc}')
            continue
        before, after = aligned[aligned.index <= end], altered[altered.index <= end]
        if not before.equals(after):
            first = before.index[(before.fillna(-9) != after.fillna(-9)).to_numpy()][0]
            leaks.append(f'weights on {first.date()} change when bars after {end.date()} change')
    record('no lookahead', not leaks, 'past weights are unaffected by future bars' if not leaks else '; '.join(leaks[:2]))
    record('speed', elapsed < TIME_LIMIT, f'{elapsed:.2f}s (limit {TIME_LIMIT:.0f}s)')
    return {'passed': all(item['passed'] for item in checks), 'checks': checks}
