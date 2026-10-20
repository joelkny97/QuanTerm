"""Options-implied metrics of an underlying, computed from one snapshot of its whole chain.

Metrics (volatilities as decimals, exposures in dollars):
- ``atm_iv_30`` / ``atm_iv_90``: at-the-money implied volatility at 30 / 90 calendar days,
  interpolated across expirations in total variance (σ²·t)
- ``term_slope``: atm_iv_90 − atm_iv_30 (positive = upward-sloping, calm; negative = stress)
- ``skew_25d``: 25-delta put IV − 25-delta call IV at the expiration nearest 30 days
- ``put_call_volume`` / ``put_call_oi``: put over call volume / open interest, all expirations
- ``gamma_exposure``: Σ gamma × OI × multiplier × S² × 1%, calls positive and puts negative,
  i.e. the dollar delta change for a 1% move under the common dealer-positioning convention
  (customers long calls, short puts); a sign convention, not an observed position
- ``delta_exposure``: Σ delta × OI × multiplier × S, the open-interest-weighted delta notional
Greeks missing or zero from the provider are recomputed with Black–Scholes from the contract's IV.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .greeks import bsm

MULTIPLIER = 100
METRICS = {
    'atm_iv_30': 'ATM implied volatility, 30 days', 'atm_iv_90': 'ATM implied volatility, 90 days', 'term_slope': 'IV term slope (90d − 30d)',
    'skew_25d': '25-delta skew (put IV − call IV)', 'put_call_volume': 'Put/call volume ratio', 'put_call_oi': 'Put/call open-interest ratio',
    'gamma_exposure': 'Gamma exposure ($ per 1% move)', 'delta_exposure': 'Delta exposure ($)', 'open_interest': 'Total open interest',
}


def _years(expiration: str, today: date) -> float:
    return (date.fromisoformat(expiration) - today).days / 365.0


def _greeks(row: Mapping[str, Any], spot: float, years: float, rate: float) -> Dict[str, float]:
    iv = row.get('iv') or 0.0
    provided = {key: row.get(key) for key in ('delta', 'gamma')}
    if iv > 0 and years > 0 and (not provided['gamma'] or provided['delta'] in (None, 0.0)):
        computed = bsm(spot, row['strike'], years, iv, rate=rate, right=row['option_type'])
        return {'delta': computed['delta'], 'gamma': computed['gamma']}
    return {'delta': provided['delta'] or 0.0, 'gamma': provided['gamma'] or 0.0}


def _atm_iv(rows: List[Mapping[str, Any]], spot: float) -> Optional[float]:
    """Average call/put IV at the strikes bracketing the spot, interpolated linearly in strike."""
    by_strike: Dict[float, List[float]] = {}
    for row in rows:
        if row.get('iv') and 0.01 < row['iv'] < 3:
            by_strike.setdefault(row['strike'], []).append(row['iv'])
    strikes = sorted(by_strike)
    if not strikes:
        return None
    level = {strike: sum(values) / len(values) for strike, values in by_strike.items()}
    below = [s for s in strikes if s <= spot]
    above = [s for s in strikes if s >= spot]
    if not below or not above:
        return level[below[-1] if below else above[0]]
    low, high = below[-1], above[0]
    if low == high:
        return level[low]
    weight = (spot - low) / (high - low)
    return level[low] * (1 - weight) + level[high] * weight


def _at_horizon(points: List[Tuple[float, float]], days: float) -> Optional[float]:
    """Interpolate ATM IV at ``days`` in total variance across (years, iv) points; flat beyond the ends."""
    points = sorted((t, iv) for t, iv in points if t > 0 and iv)
    if not points:
        return None
    target = days / 365.0
    if target <= points[0][0]:
        return points[0][1]
    if target >= points[-1][0]:
        return points[-1][1]
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t0 <= target <= t1:
            variance = v0 * v0 * t0 + (v1 * v1 * t1 - v0 * v0 * t0) * (target - t0) / (t1 - t0)
            return math.sqrt(variance / target)
    return None


def chain_metrics(rows: Iterable[Mapping[str, Any]], spot: float, *, today: Optional[date] = None, rate: float = 0.04) -> Dict[str, Optional[float]]:
    today = today or date.today()
    rows = [dict(row) for row in rows if row.get('expiration', '') > today.isoformat()]
    by_expiry: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        by_expiry.setdefault(row['expiration'], []).append(row)
    term = [(_years(expiration, today), _atm_iv(group, spot)) for expiration, group in by_expiry.items()]
    atm30, atm90 = _at_horizon(term, 30), _at_horizon(term, 90)
    skew = None
    candidates = [e for e in by_expiry if _years(e, today) * 365 >= 7]
    if candidates:
        expiry = min(candidates, key=lambda e: abs(_years(e, today) * 365 - 30))
        years = _years(expiry, today)
        quoted = [(row, _greeks(row, spot, years, rate)['delta']) for row in by_expiry[expiry] if row.get('iv') and 0.01 < row['iv'] < 3]
        puts = [(row, delta) for row, delta in quoted if row['option_type'] == 'put']
        calls = [(row, delta) for row, delta in quoted if row['option_type'] == 'call']
        if puts and calls:
            put = min(puts, key=lambda item: abs(item[1] + 0.25))[0]
            call = min(calls, key=lambda item: abs(item[1] - 0.25))[0]
            skew = put['iv'] - call['iv']
    volume = {'call': 0.0, 'put': 0.0}
    interest = {'call': 0.0, 'put': 0.0}
    gamma_exposure = delta_exposure = 0.0
    for row in rows:
        kind = row['option_type']
        volume[kind] += row.get('volume') or 0.0
        oi = row.get('open_interest') or 0.0
        interest[kind] += oi
        if oi:
            greeks = _greeks(row, spot, _years(row['expiration'], today), rate)
            sign = 1 if kind == 'call' else -1
            gamma_exposure += sign * greeks['gamma'] * oi * MULTIPLIER * spot * spot * 0.01
            delta_exposure += greeks['delta'] * oi * MULTIPLIER * spot
    ratio = lambda put, call: put / call if call else None
    return {'atm_iv_30': atm30, 'atm_iv_90': atm90, 'term_slope': atm90 - atm30 if atm30 is not None and atm90 is not None else None,
            'skew_25d': skew, 'put_call_volume': ratio(volume['put'], volume['call']), 'put_call_oi': ratio(interest['put'], interest['call']),
            'gamma_exposure': gamma_exposure, 'delta_exposure': delta_exposure, 'open_interest': interest['put'] + interest['call']}
