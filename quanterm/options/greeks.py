"""Black–Scholes–Merton prices, greeks and implied volatility for European options.

Units follow trading-desk conventions:
- ``delta`` per $1 of the underlying, ``gamma`` per $1 (change in delta)
- ``vega`` per 1 volatility point (0.01), ``theta`` per calendar day, ``rho`` per 1% rate move
Rates and dividend yields are continuous annual decimals; time is in years.
"""
from __future__ import annotations

import math
from typing import Dict, Optional

SQRT_2PI = math.sqrt(2 * math.pi)


def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT_2PI


def bsm(spot: float, strike: float, years: float, vol: float, *, rate: float = 0.0, dividend: float = 0.0, right: str = 'call') -> Dict[str, float]:
    """Price and greeks; at or past expiry the option is worth its intrinsic value with delta 0 or ±1."""
    if right not in ('call', 'put'):
        raise ValueError('right must be call or put')
    if spot <= 0 or strike <= 0:
        raise ValueError('spot and strike must be positive')
    sign = 1 if right == 'call' else -1
    if years <= 0 or vol <= 0:
        intrinsic = max(sign * (spot - strike), 0.0)
        itm = intrinsic > 0
        return {'price': intrinsic, 'delta': float(sign) if itm else 0.0, 'gamma': 0.0, 'vega': 0.0, 'theta': 0.0, 'rho': 0.0}
    root = vol * math.sqrt(years)
    d1 = (math.log(spot / strike) + (rate - dividend + 0.5 * vol * vol) * years) / root
    d2 = d1 - root
    carry, discount = math.exp(-dividend * years), math.exp(-rate * years)
    price = sign * (spot * carry * _cdf(sign * d1) - strike * discount * _cdf(sign * d2))
    delta = sign * carry * _cdf(sign * d1)
    gamma = carry * _pdf(d1) / (spot * root)
    vega = spot * carry * _pdf(d1) * math.sqrt(years)
    theta = (-spot * carry * _pdf(d1) * vol / (2 * math.sqrt(years))
             - sign * rate * strike * discount * _cdf(sign * d2) + sign * dividend * spot * carry * _cdf(sign * d1))
    rho = sign * strike * years * discount * _cdf(sign * d2)
    return {'price': price, 'delta': delta, 'gamma': gamma, 'vega': vega / 100, 'theta': theta / 365, 'rho': rho / 100}


def implied_vol(price: float, spot: float, strike: float, years: float, *, rate: float = 0.0, dividend: float = 0.0, right: str = 'call',
                low: float = 1e-4, high: float = 5.0, tolerance: float = 1e-10) -> Optional[float]:
    """Volatility that reproduces ``price`` (bisection, robust for deep in/out of the money); None if no solution."""
    if years <= 0 or price <= 0:
        return None
    lo_price = bsm(spot, strike, years, low, rate=rate, dividend=dividend, right=right)['price']
    hi_price = bsm(spot, strike, years, high, rate=rate, dividend=dividend, right=right)['price']
    if not lo_price <= price <= hi_price:
        return None
    # Converge on the volatility interval, not the price: tiny out-of-the-money prices need it.
    while high - low > tolerance:
        mid = 0.5 * (low + high)
        value = bsm(spot, strike, years, mid, rate=rate, dividend=dividend, right=right)['price']
        if value == price:
            return mid
        low, high = (mid, high) if value < price else (low, mid)
    return 0.5 * (low + high)
