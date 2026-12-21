"""Stage ``qc_gate``: data-quality checks and conservative, causal, recorded cleansing.

Checks per symbol (thresholds in ``AutoQuantConfig``): minimum history, missing closes,
non-positive prices, extreme daily moves, session coverage against the business-day
calendar, staleness against ``as_of``, and duplicates found at pull time. Cleansing only
ever uses past data and is recorded as a replayable recipe:

1. drop rows with a non-positive close (impossible prices);
2. forward-fill missing closes for at most ``qc_max_ffill`` consecutive sessions
   (the previous close; never a future value);
3. drop rows still missing a close.

Prices are never winsorized or smoothed — that would manufacture signal and distort
backtests. A symbol that fails any check is excluded; the gate fails when fewer than
``min_symbols`` symbols survive. The gate prefers rejecting bad data to rescuing it.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pandas as pd

from .data import as_of_date
from .stages import FAILED, PASSED, StageContext, StageOutcome


def cleanse(frame: pd.DataFrame, max_ffill: int) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Apply the recipe; returns the cleaned frame and how many rows each step touched."""
    out = frame.copy()
    impossible = out['close'] <= 0
    out = out[~impossible]
    missing_before = int(out['close'].isna().sum())
    filled = out['close'].ffill(limit=max_ffill) if max_ffill else out['close']
    filled_count = missing_before - int(filled.isna().sum())
    out = out.assign(close=filled)
    for column in ('open', 'high', 'low'):
        out[column] = out[column].fillna(out['close'])  # a filled session carries its close as OHLC
    dropped = int(out['close'].isna().sum())
    out = out[out['close'].notna()]
    return out, {'non_positive_dropped': int(impossible.sum()), 'closes_forward_filled': int(filled_count), 'missing_dropped': dropped}


def check(frame: pd.DataFrame, duplicates: int, as_of: str, config: Dict[str, Any]) -> Tuple[List[str], Dict[str, Any]]:
    """Failure reasons (empty = passed) and the measured values, for one symbol's raw frame."""
    rows = len(frame)
    closes = frame['close']
    missing = float(closes.isna().mean()) if rows else 1.0
    positive = closes[closes > 0]
    returns = positive.pct_change(fill_method=None).dropna()
    extreme = int((returns.abs() > config['qc_max_abs_return']).sum())
    if rows:
        expected = len(pd.bdate_range(frame.index.min().date(), frame.index.max().date()))
        coverage = rows / expected if expected else 0.0
        stale = len(pd.bdate_range(frame.index.max().date(), as_of_date(as_of))) - 1
    else:
        coverage, stale = 0.0, None
    measured = {'rows': rows, 'missing_ratio': missing, 'non_positive': int((closes <= 0).sum()), 'extreme_moves': extreme,
                'coverage': coverage, 'stale_sessions': stale, 'duplicates': duplicates}
    reasons = []
    if rows < config['qc_min_rows']:
        reasons.append(f"only {rows} sessions (need {config['qc_min_rows']})")
    if missing > config['qc_max_missing']:
        reasons.append(f"{missing:.1%} of closes missing (limit {config['qc_max_missing']:.0%})")
    if rows and measured['non_positive'] > max(1, 0.01 * rows):
        reasons.append(f"{measured['non_positive']} non-positive closes")
    if extreme > config['qc_max_extreme']:
        reasons.append(f"{extreme} daily moves beyond ±{config['qc_max_abs_return']:.0%} (limit {config['qc_max_extreme']}); likely bad data")
    if coverage < config['qc_min_coverage']:
        reasons.append(f"covers {coverage:.0%} of business days (need {config['qc_min_coverage']:.0%})")
    if stale is not None and stale > config['qc_max_stale_days']:
        reasons.append(f"last bar is {stale} sessions before as_of (limit {config['qc_max_stale_days']})")
    return reasons, measured


def qc_gate(context: StageContext) -> StageOutcome:
    config = context.config
    pulled = context.outputs['data_pull']['symbols']
    passed: Dict[str, Dict[str, Any]] = {}
    failed: Dict[str, List[str]] = {}
    measured: Dict[str, Dict[str, Any]] = {}
    artifacts = []
    for symbol, info in pulled.items():
        raw = context.artifacts.open(info['artifact'])
        reasons, values = check(raw, info['duplicates'], context.as_of, config)
        measured[symbol] = values
        if reasons:
            failed[symbol] = reasons
            continue
        clean, touched = cleanse(raw, int(config['qc_max_ffill']))
        if len(clean) < config['qc_min_rows']:
            failed[symbol] = [f'only {len(clean)} sessions left after cleansing']
            continue
        handle = context.artifacts.put(clean, f"clean-{info['slug']}")
        artifacts.append(handle.id)
        passed[symbol] = {'artifact': handle.id, 'slug': info['slug'], 'rows': len(clean), 'cleansing': touched}
    recipe = ['de-duplicate sessions, keeping the last bar (at pull time)', 'drop non-positive closes',
              f"forward-fill missing closes for at most {config['qc_max_ffill']} sessions", 'drop rows still missing a close']
    output = {'passed': passed, 'failed': failed, 'measured': measured, 'recipe': recipe}
    need = min(int(config['min_symbols']), len(pulled))
    if len(passed) < max(need, 1):
        detail = '; '.join(f'{symbol}: {", ".join(reasons)}' for symbol, reasons in list(failed.items())[:3])
        return StageOutcome(FAILED, f'{len(passed)} of {len(pulled)} symbol(s) passed QC (need {max(need, 1)}): {detail}', output=output)
    note = f'; excluded {", ".join(failed)}' if failed else ''
    return StageOutcome(PASSED, f'{len(passed)} of {len(pulled)} symbol(s) passed QC{note}', output=output, artifacts=tuple(artifacts))
