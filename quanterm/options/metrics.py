"""Options-implied metrics of an underlying, computed from one snapshot of its whole chain.

Metrics (volatilities as decimals, exposures in dollars):
- ``atm_iv_30`` / ``atm_iv_90``: at-the-money implied volatility at 30 / 90 calendar days,
  interpolated across expirations in total variance (σ²·t)
- ``term_slope``: atm_iv_90 − atm_iv_30 (positive = upward-sloping, calm; negative = stress)
- ``skew_25d``: 25-delta put IV − 25-delta call IV at the expiration nearest 30 days
- ``put_call_volume`` / ``put_call_oi``: put over call volume / open interest, all expirations
- ``gamma_exposure``: Σ gamma × OI × multiplier × S² × 1%, calls positive and puts negative;
  the dollar change in net delta for a 1% move under the SpotGamma/SqueezeMetrics dealer
  convention (dealers long calls, short puts). A sign convention, not an observed position.
- ``delta_exposure``: Σ delta × OI × multiplier × S, the open-interest-weighted dealer delta
  notional under the same convention (put delta is already negative).

Dealer-positioning layer (for gamma-regime strategies; see docs/options-gamma-strategy):
- ``dealer_gamma_exposure``: ``gamma_exposure`` recomputed with an explicit, switchable sign
  convention (default ``long_calls_short_puts``, equal to ``gamma_exposure``). Positive means
  dealers are net long gamma, so hedging dampens moves (mean-reverting, "calm"); negative means
  dealers are net short gamma, so hedging amplifies moves — the regime to avoid.
- ``dealer_gamma_norm``: dealer gamma ÷ gross gamma, in [-1, 1]; the net gamma tilt, comparable
  across names and over time (raw dollar GEX is not).
- ``gamma_flip``: the spot level at which net dealer gamma crosses zero (BSM-recomputed on a grid
  around spot), nearest to spot; the boundary between the long- and short-gamma regimes.
- ``spot_vs_flip``: (spot − gamma_flip) / spot; positive = above the flip (long-gamma regime).
Greeks missing or zero from the provider are recomputed with Black–Scholes from the contract's IV.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .greeks import bsm

MULTIPLIER = 100
# Per-right sign applied to gamma/delta to turn customer open interest into a dealer position.
DEALER_CONVENTIONS = {
    'long_calls_short_puts': {'call': 1.0, 'put': -1.0},  # SpotGamma / SqueezeMetrics GEX (default)
    'short_calls_long_puts': {'call': -1.0, 'put': 1.0},  # the mirror, for books positioned the other way
}
DEFAULT_CONVENTION = 'long_calls_short_puts'
METRICS = {
    'atm_iv_30': 'ATM implied volatility, 30 days', 'atm_iv_90': 'ATM implied volatility, 90 days', 'term_slope': 'IV term slope (90d − 30d)',
    'skew_25d': '25-delta skew (put IV − call IV)', 'put_call_volume': 'Put/call volume ratio', 'put_call_oi': 'Put/call open-interest ratio',
    'gamma_exposure': 'Gamma exposure ($ per 1% move)', 'delta_exposure': 'Delta exposure ($)', 'open_interest': 'Total open interest',
    'dealer_gamma_exposure': 'Dealer gamma exposure ($ per 1% move)', 'dealer_gamma_norm': 'Dealer gamma tilt (net ÷ gross, −1..1)',
    'gamma_flip': 'Gamma flip spot level', 'spot_vs_flip': 'Spot vs gamma flip ((S − flip) ÷ S)',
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


def _net_dealer_gamma(rows: List[Mapping[str, Any]], spot: float, today: date, rate: float, signs: Mapping[str, float]) -> float:
    """Net dealer gamma exposure ($ per 1% move) at a hypothetical ``spot``, recomputed from each IV."""
    total = 0.0
    for row in rows:
        oi, iv = row.get('open_interest') or 0.0, row.get('iv') or 0.0
        years = _years(row['expiration'], today)
        if oi and iv > 0 and years > 0:
            gamma = bsm(spot, row['strike'], years, iv, rate=rate, right=row['option_type'])['gamma']
            total += signs[row['option_type']] * gamma * oi * MULTIPLIER * spot * spot * 0.01
    return total


def _gamma_flip(rows: List[Mapping[str, Any]], spot: float, today: date, rate: float, signs: Mapping[str, float],
                span: float, steps: int) -> Optional[float]:
    """Spot level where net dealer gamma crosses zero, nearest to spot; None if it does not cross within ±span."""
    if spot <= 0 or steps < 2 or span <= 0:
        return None
    levels = [spot * (1 - span + 2 * span * i / (steps - 1)) for i in range(steps)]
    # Zeros are skipped so an identically flat (e.g. perfectly balanced) curve reports no flip;
    # a crossing is a sign change between two non-zero points, interpolated linearly to zero.
    curve = [(level, value) for level in levels if (value := _net_dealer_gamma(rows, level, today, rate, signs))]
    crossings: List[float] = []
    for (s0, v0), (s1, v1) in zip(curve, curve[1:]):
        if v0 * v1 < 0:
            crossings.append(s0 + (s1 - s0) * (-v0) / (v1 - v0))
    return min(crossings, key=lambda level: abs(level - spot)) if crossings else None


def chain_metrics(rows: Iterable[Mapping[str, Any]], spot: float, *, today: Optional[date] = None, rate: float = 0.04,
                  convention: str = DEFAULT_CONVENTION, flip_span: float = 0.15, flip_steps: int = 41) -> Dict[str, Optional[float]]:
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
    signs = DEALER_CONVENTIONS.get(convention) or DEALER_CONVENTIONS[DEFAULT_CONVENTION]
    volume = {'call': 0.0, 'put': 0.0}
    interest = {'call': 0.0, 'put': 0.0}
    gamma_exposure = delta_exposure = dealer_gamma = gross_gamma = 0.0
    for row in rows:
        kind = row['option_type']
        volume[kind] += row.get('volume') or 0.0
        oi = row.get('open_interest') or 0.0
        interest[kind] += oi
        if oi:
            greeks = _greeks(row, spot, _years(row['expiration'], today), rate)
            sign = 1 if kind == 'call' else -1
            dollar_gamma = greeks['gamma'] * oi * MULTIPLIER * spot * spot * 0.01
            gamma_exposure += sign * dollar_gamma
            dealer_gamma += signs[kind] * dollar_gamma
            gross_gamma += abs(dollar_gamma)
            delta_exposure += greeks['delta'] * oi * MULTIPLIER * spot
    flip = _gamma_flip(rows, spot, today, rate, signs, flip_span, flip_steps) if spot > 0 else None
    ratio = lambda put, call: put / call if call else None
    return {'atm_iv_30': atm30, 'atm_iv_90': atm90, 'term_slope': atm90 - atm30 if atm30 is not None and atm90 is not None else None,
            'skew_25d': skew, 'put_call_volume': ratio(volume['put'], volume['call']), 'put_call_oi': ratio(interest['put'], interest['call']),
            'gamma_exposure': gamma_exposure, 'delta_exposure': delta_exposure, 'open_interest': interest['put'] + interest['call'],
            'dealer_gamma_exposure': dealer_gamma, 'dealer_gamma_norm': dealer_gamma / gross_gamma if gross_gamma else None,
            'gamma_flip': flip, 'spot_vs_flip': (spot - flip) / spot if flip and spot > 0 else None}
