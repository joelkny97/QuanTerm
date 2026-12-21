"""Thin helpers over QuanTerm's reference backtester (``quanterm.research.research_backtest``).

AutoQuant never simulates fills itself: every number comes from the same engine, costs,
next-open convention and causality check the research lab and live signals use. These
helpers only run it on a stage's frames and slice the results by the in-sample /
out-of-sample split.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Mapping, Optional

import numpy as np
import pandas as pd

from .data import frame_to_rows

PERIODS = 252


def run(symbol: str, frame: pd.DataFrame, definition: Mapping[str, Any], config: Mapping[str, Any], *, cost_multiplier: float = 1.0,
        max_weight: float = 1.0) -> Dict[str, Any]:
    from quanterm.research import ResearchConfig, research_backtest
    settings = ResearchConfig(symbol, strategy_definition=dict(definition), commission_bps=float(config['commission_bps']) * cost_multiplier,
                              slippage_bps=float(config['slippage_bps']) * cost_multiplier, allow_short=bool(config['allow_short']),
                              max_weight=max_weight)
    return research_backtest(frame_to_rows(symbol, frame), settings, source='autoquant')


def returns(report: Mapping[str, Any]) -> pd.Series:
    """Daily strategy returns from the equity curve, indexed by session date (UTC midnight)."""
    curves = report['curves']
    equity = pd.Series(curves['equity'], index=pd.to_datetime([stamp[:10] for stamp in curves['timestamps']], utc=True), dtype=float)
    initial = float(report['manifest']['config']['initial_cash'])
    return equity / equity.shift(1).fillna(initial) - 1


def trades(report: Mapping[str, Any], *, since: Optional[pd.Timestamp] = None, before: Optional[pd.Timestamp] = None) -> int:
    count = 0
    for fill in report['fills']:
        day = pd.Timestamp(str(fill['timestamp'])[:10], tz='UTC')
        if (since is None or day >= since) and (before is None or day < before):
            count += 1
    return count


def sharpe(series: pd.Series) -> Optional[float]:
    values = series.dropna().to_numpy(dtype=float)
    if len(values) < 2 or values.std(ddof=1) < 1e-12:
        return None
    return float(math.sqrt(PERIODS) * values.mean() / values.std(ddof=1))


def sortino(series: pd.Series) -> Optional[float]:
    values = series.dropna().to_numpy(dtype=float)
    downside = values[values < 0]
    if len(values) < 2 or len(downside) < 2 or downside.std(ddof=1) < 1e-12:
        return None
    return float(math.sqrt(PERIODS) * values.mean() / math.sqrt(np.mean(downside ** 2)))


def calmar(series: pd.Series) -> Optional[float]:
    values = series.dropna()
    if len(values) < 2:
        return None
    wealth = (1 + values).cumprod()
    drawdown = float((1 - wealth / wealth.cummax()).max())
    years = len(values) / PERIODS
    growth = float(wealth.iloc[-1]) ** (1 / years) - 1 if years > 0 and wealth.iloc[-1] > 0 else None
    return growth / drawdown if growth is not None and drawdown > 1e-9 else None


OBJECTIVES = {'sharpe': sharpe, 'sortino': sortino, 'calmar': calmar}


def split(series: pd.Series, at: pd.Timestamp):
    return series[series.index < at], series[series.index >= at]
