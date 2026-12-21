"""Stage ``stat_gate``: basic statistical tests before any feature or signal work.

Reuses the research lab's tests (``quanterm.research.stats``: ADF, KPSS, Hurst, half-life,
Ljung–Box/ACF) and adds a Lo–MacKinlay variance ratio and Jarque–Bera, all computed in code.

Every diagnostic runs on the **in-sample window only** (the same split feature screening and the
solver use), so nothing learned here can leak the held-out window the backtest gate judges.

A symbol is *usable* when its returns sample is large enough, has non-zero variance and is
stationary (ADF on returns rejects a unit root at 5%). The gate fails when no symbol is
usable. It also records *style evidence* the hypothesis stage reads:
- ``mean_reversion``: log price ADF p < 0.10, or Hurst < 0.45, or half-life within 1–60 sessions;
- ``momentum``: variance ratio VR(5) > 1.10, or positive lag-1 autocorrelation with Ljung–Box p < 0.05;
- ``none``: neither.
Style evidence never fails the gate; the backtest gate judges whether a signal exists.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from .artifacts import json_safe
from .data import split_point
from .stages import FAILED, PASSED, StageContext, StageOutcome


def variance_ratio(returns: pd.Series, horizon: int = 5) -> Optional[float]:
    """Var of ``horizon``-period log returns over ``horizon`` × var of one-period log returns (1 = random walk)."""
    logs = np.log1p(returns.dropna())
    if len(logs) < horizon * 10 or logs.var() <= 0:
        return None
    multi = logs.rolling(horizon).sum().dropna()
    return float(multi.var() / (horizon * logs.var()))


def diagnose(frame: pd.DataFrame, symbol: str, minimum: int) -> Dict[str, Any]:
    from scipy.stats import jarque_bera
    from quanterm.research import stats as lab
    panel = {symbol: frame}
    returns = frame['close'].pct_change(fill_method=None).dropna()
    out: Dict[str, Any] = {'observations': int(len(returns)), 'reasons': []}
    if len(returns) < minimum:
        out['reasons'].append(f'only {len(returns)} returns (need {minimum})')
        out['usable'] = False
        return out
    if not returns.std() > 0:
        out['reasons'].append('returns have zero variance')
        out['usable'] = False
        return out
    level = lab.stationarity(panel, [symbol], transform='log_price')['rows'][0]
    rets = lab.stationarity(panel, [symbol], transform='returns')['rows'][0]
    autocorr = lab.autocorrelation(panel, [symbol], transform='returns', nlags=10)['rows'][0]
    jb_stat, jb_p = jarque_bera(returns.to_numpy())
    vr = variance_ratio(returns)
    acf1 = autocorr['acf'][0] if autocorr['acf'] else None
    out.update({
        'level_adf_p': level['adf_p'], 'level_kpss_p': level['kpss_p'], 'hurst': level['hurst'], 'half_life': level['half_life'],
        'returns_adf_p': rets['adf_p'], 'returns_verdict': rets['verdict'], 'acf1': acf1, 'ljung_box_p': autocorr['ljung_box_p'],
        'variance_ratio_5': vr, 'jarque_bera_p': float(jb_p), 'annualized_volatility': float(returns.std() * math.sqrt(252)),
    })
    if rets['adf_p'] is None or rets['adf_p'] >= 0.05:
        out['reasons'].append('returns are not stationary (ADF p ≥ 0.05)')
    out['usable'] = not out['reasons']
    reverting = (level['adf_p'] is not None and level['adf_p'] < 0.10) or (level['hurst'] is not None and level['hurst'] < 0.45) \
        or (level['half_life'] is not None and 1 <= level['half_life'] <= 60)
    trending = (vr is not None and vr > 1.10) or (acf1 is not None and acf1 > 0 and (autocorr['ljung_box_p'] or 1) < 0.05)
    out['style'] = 'mean_reversion' if reverting and not trending else 'momentum' if trending and not reverting else \
        ('mixed' if reverting and trending else 'none')
    return json_safe(out)


def stat_gate(context: StageContext) -> StageOutcome:
    minimum = int(context.config['stat_min_observations'])
    fraction = float(context.config['in_sample_fraction'])
    results: Dict[str, Dict[str, Any]] = {}
    for symbol, info in context.outputs['qc_gate']['passed'].items():
        frame = context.artifacts.open(info['artifact'])
        in_sample = frame[frame.index < split_point(frame, fraction)]  # never let diagnostics see the held-out window
        try:
            results[symbol] = diagnose(in_sample, symbol, minimum)
        except ValueError as exc:
            results[symbol] = {'usable': False, 'reasons': [str(exc)[:200]]}
    usable = [symbol for symbol, item in results.items() if item.get('usable')]
    styles = {symbol: results[symbol].get('style', 'none') for symbol in usable}
    output = {'symbols': results, 'usable': usable, 'styles': styles}
    if not usable:
        detail = '; '.join(f"{symbol}: {', '.join(item.get('reasons') or [])}" for symbol, item in list(results.items())[:3])
        return StageOutcome(FAILED, f'no symbol is statistically usable: {detail}', output=output)
    summary = ', '.join(f'{symbol} ({style})' for symbol, style in styles.items())
    return StageOutcome(PASSED, f'{len(usable)} usable symbol(s): {summary}', output=output)
