"""Data-quality checks for daily bars, run before research and backtests trust a dataset.

``assess`` never modifies rows. ``clean`` drops rows that cannot be priced (missing or
non-positive OHLC) and reports what it removed; it never fills or invents prices.
"""
from __future__ import annotations

from datetime import date
from math import isfinite, log
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .adjustments import AdjustmentError, compute_factors, detect_basis, dividend_of, reconcile, session_of, sort_rows, split_of

COMMON_RATIOS = (2, 3, 4, 5, 8, 10, 15, 20, 1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 8, 1 / 10, 1 / 15, 1 / 20, 3 / 2, 2 / 3)
EXAMPLES = 5


def _price(row: Mapping[str, Any], key: str) -> Optional[float]:
    value = row.get(key)
    try:
        result = float(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None
    return result if result is not None and isfinite(result) else None


def _issue(code: str, severity: str, message: str, sessions: Sequence[date] = ()) -> Dict[str, Any]:
    return {'code': code, 'severity': severity, 'message': message, 'count': len(sessions),
            'sessions': [session.isoformat() for session in sessions[:EXAMPLES]]}


def clean(rows: Iterable[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Drop rows whose OHLC is missing or non-positive (e.g. Yahoo's null bars for halted days)."""
    kept, dropped = [], []
    for row in rows:
        prices = [_price(row, key) for key in ('open', 'high', 'low', 'close')]
        if any(value is None or value <= 0 for value in prices):
            dropped.append(session_of(row).isoformat())
            continue
        kept.append(dict(row))
    return kept, dropped


def repair_ranges(rows: Iterable[Mapping[str, Any]], *, tolerance: float = 0.005) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Widen high/low to contain open and close when they miss by at most ``tolerance`` (relative).

    Providers that snapshot the close at a different time than the range (Yahoo FX, some
    crypto venues) produce small inconsistencies. Open and close are kept as observed;
    larger violations are left for ``assess`` to report as errors.
    """
    out, repaired = [], []
    for row in rows:
        item = dict(row)
        o, h, l, c = (_price(item, key) for key in ('open', 'high', 'low', 'close'))
        if None not in (o, h, l, c) and c > 0 and not l <= min(o, c) <= max(o, c) <= h:
            excess = max(max(o, c) - h, l - min(o, c), 0.0) / c
            if excess <= tolerance and l <= h:
                item['high'], item['low'] = max(h, o, c), min(l, o, c)
                repaired.append(session_of(item).isoformat())
        out.append(item)
    return out, repaired


def assess(rows: Iterable[Mapping[str, Any]], *, provider: Optional[str] = None, asset_class: str = 'equity',
           max_gap_days: int = 5, jump_threshold: float = 0.35, stale_run: int = 5) -> Dict[str, Any]:
    """Return {'passed', 'issues', 'stats'}. Errors fail the dataset; warnings need a human look."""
    original = list(rows)
    try:
        ordered = sort_rows(original)
    except (AdjustmentError, ValueError) as exc:
        return {'passed': False, 'issues': [_issue('schema', 'error', str(exc))], 'stats': {'rows': len(original)}}
    issues: List[Dict[str, Any]] = []
    sessions = [session_of(row) for row in ordered]
    if len(ordered) < len(original):
        issues.append(_issue('duplicate', 'warning', f'{len(original) - len(ordered)} duplicate sessions; the last row per session was kept'))

    missing = [s for s, row in zip(sessions, ordered) if any(_price(row, key) is None for key in ('open', 'high', 'low', 'close'))]
    if missing:
        issues.append(_issue('missing_price', 'error', 'rows with missing OHLC prices', missing))
    bad = [s for s, row in zip(sessions, ordered) if any((_price(row, key) or 1) <= 0 for key in ('open', 'high', 'low', 'close'))]
    if bad:
        issues.append(_issue('non_positive_price', 'error', 'rows with zero or negative prices', bad))
    inverted = []
    for s, row in zip(sessions, ordered):
        o, h, l, c = (_price(row, key) for key in ('open', 'high', 'low', 'close'))
        if None not in (o, h, l, c) and not l <= min(o, c) <= max(o, c) <= h:
            inverted.append(s)
    if inverted:
        issues.append(_issue('ohlc_range', 'error', 'open/close outside the high–low range', inverted))
    if asset_class == 'equity':
        zero = [s for s, row in zip(sessions, ordered) if _price(row, 'volume') == 0]
        if zero:
            issues.append(_issue('zero_volume', 'warning', 'sessions with zero volume (holiday, halt or missing volume)', zero))

    gaps = [later for earlier, later in zip(sessions, sessions[1:]) if (later - earlier).days > max_gap_days]
    if gaps:
        issues.append(_issue('gap', 'warning', f'gaps longer than {max_gap_days} calendar days (missing history?)', gaps))

    closes = [_price(row, 'close') for row in ordered]
    stale, run = [], 1
    for i in range(1, len(closes)):
        run = run + 1 if closes[i] is not None and closes[i] == closes[i - 1] else 1
        if run == stale_run:
            stale.append(sessions[i])
    if stale:
        issues.append(_issue('stale_price', 'warning', f'close unchanged for {stale_run}+ sessions', stale))

    basis = detect_basis(ordered, provider)
    try:
        factors = compute_factors(ordered, basis)
    except AdjustmentError as exc:
        issues.append(_issue('corporate_action', 'error', str(exc)))
        factors = None
    jumps, missing_splits = [], []
    if factors is not None:
        for i in range(1, len(ordered)):
            before, after = closes[i - 1], closes[i]
            if not before or not after or before <= 0 or after <= 0:
                continue
            # Compare on the split-adjusted basis so recorded splits don't look like jumps.
            move = (after * factors.to_split[i]) / (before * factors.to_split[i - 1])
            if abs(move - 1) <= jump_threshold:
                continue
            if any(abs(log(move * ratio)) < 0.04 for ratio in COMMON_RATIOS) and split_of(ordered[i]) == 1.0:
                missing_splits.append(sessions[i])
            else:
                jumps.append(sessions[i])
    if missing_splits:
        # A crash or spike can land near a split ratio too, so this needs a human look rather than failing the data.
        issues.append(_issue('possible_unrecorded_split', 'warning', 'price moved by about a common split ratio with no split recorded; check whether it was a split or a real move', missing_splits))
    if jumps:
        issues.append(_issue('jump', 'warning', f'close-to-close moves above {jump_threshold:.0%}', jumps))

    dividends = sum(1 for row in ordered if dividend_of(row))
    splits = sum(1 for row in ordered if split_of(row) != 1.0)
    reconciliation = None
    if factors is not None:
        reconciliation = reconcile(ordered, basis=basis)
        if reconciliation['max_error'] is not None and reconciliation['max_error'] > 0.005:
            issues.append(_issue('adjustment_mismatch', 'warning',
                                 f'provider adjusted close differs from the recorded actions by up to {reconciliation["max_error"]:.2%}'
                                 + ('; dividends are recovered from adjusted close when adjusting' if not dividends else ''),
                                 [date.fromisoformat(reconciliation['session'])]))

    return {
        'passed': not any(issue['severity'] == 'error' for issue in issues),
        'issues': issues,
        'stats': {'rows': len(ordered), 'first': sessions[0].isoformat() if sessions else None,
                  'last': sessions[-1].isoformat() if sessions else None, 'basis': basis,
                  'dividends': dividends, 'splits': splits, 'reconciliation': reconciliation},
    }
