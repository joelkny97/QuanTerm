"""Contract checks for SDK strategies on synthetic data: shape, range, determinism, causality and speed."""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from . import Panel, Strategy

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


def run(strategy: Strategy, panel: Panel) -> pd.Series:
    strategy.fit(panel)
    result = strategy.signals(panel)
    if not isinstance(result, pd.Series):
        raise TypeError(f'signals must return a pandas Series, got {type(result).__name__}')
    return result


def check(strategy_cls: type, params: Optional[Dict[str, Any]] = None, *, bars: int = 600) -> Dict[str, Any]:
    checks: list[Dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str = '') -> bool:
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})
        return passed

    try:
        instance = strategy_cls(strategy_cls.build_params(params))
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
    record('range', values.size > 0 and np.isfinite(values).all() and values.min() >= 0 and values.max() <= 1,
           f'{values.size} weights in [{values.min():.3f}, {values.max():.3f}]' if values.size else 'no non-missing weights')
    try:
        again = run(strategy_cls(strategy_cls.build_params(params)), panel).reindex(panel.index)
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
            altered = run(strategy_cls(strategy_cls.build_params(params)), Panel(shuffled, panel.primary)).reindex(panel.index)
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
