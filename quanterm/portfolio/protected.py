"""A 30+ day stock sleeve with a rolling, >30-day-expiry protective-put overlay.

Two pieces, each reusable on its own:

- ``overlay``: given a daily NAV series for a buy-and-hold (or periodically rebalanced)
  stock sleeve, simulates a rolling long put bought against the whole sleeve. Each put is
  struck ``otm_pct`` below the NAV at purchase, held ``roll_days`` calendar days (so it is
  bought with, and spends almost its whole life at, more than 30 days to expiry) and rolled
  into a fresh one once its remaining life drops below ``min_dte``. Real listed-option history
  is not available for free, so each put is priced with Black-Scholes from the sleeve's own
  trailing realized volatility, marked up by ``vol_premium`` for the volatility risk premium
  (puts trade above realized vol on average) — a modeled, not quoted, cost. This is an honest
  approximation of a portfolio-level protective put, not a per-name options backtest.
- ``propose_puts``: live, per-name protective puts to actually place today, read from Cboe's
  delayed chain (``quanterm.feeds.options``) for each symbol in a stock sleeve's weights, picked
  as the contract nearest ``otm_pct`` below spot among those with at least ``min_dte`` days left.

Metrics (Sharpe, CAGR, max drawdown) come from ``quanterm.analytics.performance_metrics`` so the
protected and unprotected sleeves are judged the same way.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from quanterm.analytics import drawdown_series, performance_metrics
from quanterm.options.greeks import bsm

PERIODS = 252


def _realized_vol(returns: pd.Series, window: int) -> pd.Series:
    return returns.rolling(window).std(ddof=1) * math.sqrt(PERIODS)


def overlay(nav: pd.Series, *, otm_pct: float = 0.10, roll_days: int = 45, min_dte: int = 30,
            vol_window: int = 63, vol_premium: float = 1.15, rate: float = 0.04) -> Dict[str, Any]:
    """Simulate a rolling protective put on ``nav`` (a daily NAV series, index = trading days).

    The put is marked to market every day with Black-Scholes (fixed at the volatility used to
    price it), not just settled at expiry, so it cushions a drawdown that happens mid-cycle, the
    way a real held option's value would. Returns the protected NAV series alongside the
    unprotected one and both sets of metrics.
    """
    if roll_days <= min_dte:
        raise ValueError('roll_days must be greater than min_dte, or every put would be rolled the day it is bought')
    nav = nav.dropna()
    if len(nav) < vol_window + 20:
        raise ValueError(f'need at least {vol_window + 20} sessions of NAV history')
    returns = nav.pct_change(fill_method=None)
    vol = _realized_vol(returns, vol_window)
    dates = nav.index
    protected = np.empty(len(nav))
    cash_ledger = 0.0  # cumulative realized cash flow: premiums paid (negative) and roll-time sales (positive)
    premium_paid_total = realized_total = 0.0
    position: Optional[Dict[str, Any]] = None
    rolls: List[Dict[str, Any]] = []
    for i, day in enumerate(dates):
        spot = float(nav.iloc[i])
        if position is not None and (position['expiry_i'] - i) <= min_dte:
            years_left = max(position['expiry_i'] - i, 0) / 365.0
            sale_value = bsm(spot, position['strike'], years_left, position['iv'], rate=rate, right='put')['price'] if years_left > 0 \
                else max(position['strike'] - spot, 0.0)
            cash_ledger += sale_value
            realized_total += sale_value
            rolls[-1]['sold_for'] = round(sale_value, 4)
            position = None
        if position is None:
            iv_sample = float(vol.iloc[i]) if i < len(vol) and np.isfinite(vol.iloc[i]) else None
            if iv_sample is not None:  # no hedge during the warm-up before realized vol is available
                iv = iv_sample * vol_premium
                strike = spot * (1 - otm_pct)
                premium = bsm(spot, strike, roll_days / 365.0, iv, rate=rate, right='put')['price']
                cash_ledger -= premium
                premium_paid_total += premium
                position = {'strike': strike, 'iv': iv, 'expiry_i': i + roll_days}
                rolls.append({'date': day.date().isoformat(), 'nav': spot, 'strike': round(strike, 2), 'implied_vol': round(iv, 4),
                              'dte_at_purchase': roll_days, 'premium': round(premium, 4), 'sold_for': None})
        if position is not None:
            years_left = max(position['expiry_i'] - i, 0) / 365.0
            mtm = bsm(spot, position['strike'], years_left, position['iv'], rate=rate, right='put')['price'] if years_left > 0 \
                else max(position['strike'] - spot, 0.0)
        else:
            mtm = 0.0
        protected[i] = spot + cash_ledger + mtm
    protected_series = pd.Series(protected, index=dates)
    unprotected_metrics = performance_metrics(nav.to_numpy())
    protected_metrics = performance_metrics(protected_series.to_numpy())
    return {
        'dates': [d.date().isoformat() for d in dates],
        'unprotected_nav': [float(v) for v in nav],
        'protected_nav': [float(v) for v in protected_series],
        'unprotected_metrics': unprotected_metrics,
        'protected_metrics': protected_metrics,
        'unprotected_drawdown': [float(v) for v in drawdown_series(nav.to_numpy())],
        'protected_drawdown': [float(v) for v in drawdown_series(protected_series.to_numpy())],
        'rolls': rolls,
        'total_premium_paid': float(premium_paid_total),
        'total_realized_from_rolls': float(realized_total),
        'settings': {'otm_pct': otm_pct, 'roll_days': roll_days, 'min_dte': min_dte, 'vol_window': vol_window,
                     'vol_premium': vol_premium, 'rate': rate},
        'notes': [
            'put premiums are modeled from the sleeve\'s own trailing realized volatility (BSM), not quoted option prices: '
            'free historical options chains do not go back far enough for this kind of backtest',
            f'each put is bought with {roll_days} days to expiry and rolled once {min_dte} or fewer remain, so it spends '
            'almost all of its life beyond the 30-day expiry threshold',
            'one put per roll, struck once at purchase: a real book would also need to decide whether to reset the strike '
            'intra-cycle as the sleeve moves, which this model does not do',
        ],
    }


def _years_to(expiration: str, today: date) -> float:
    return (date.fromisoformat(expiration) - today).days / 365.0


def propose_puts(weights: Mapping[str, float], capital: float, *, otm_pct: float = 0.10, min_dte: int = 30,
                 fetch_contracts: Optional[Callable[[str], Dict[str, Any]]] = None, today: Optional[date] = None) -> Dict[str, Any]:
    """Live, per-name protective puts: for each weighted symbol, the listed put nearest ``otm_pct``
    below spot among contracts with at least ``min_dte`` days to expiry, sized to the position."""
    if fetch_contracts is None:
        from quanterm.feeds.options import fetch_contracts
    today = today or date.today()
    proposals: List[Dict[str, Any]] = []
    total_premium = 0.0
    for symbol, weight in sorted(weights.items(), key=lambda pair: -abs(pair[1])):
        if weight <= 0:
            continue
        try:
            found = fetch_contracts(symbol)
        except Exception as exc:
            proposals.append({'symbol': symbol, 'status': f'chain unavailable: {exc}'})
            continue
        spot = found.get('underlying')
        if not spot:
            proposals.append({'symbol': symbol, 'status': 'no underlying quote'})
            continue
        position_value = capital * weight
        shares = math.floor(position_value / spot)
        candidates = [row for row in found['rows'] if row['option_type'] == 'put' and _years_to(row['expiration'], today) * 365 >= min_dte
                     and row.get('bid') and row.get('ask')]
        if not shares or not candidates:
            proposals.append({'symbol': symbol, 'spot': spot, 'shares': shares, 'status': 'no shares to cover' if not shares else f'no listed put with >= {min_dte} days to expiry'})
            continue
        target_strike = spot * (1 - otm_pct)
        best = min(candidates, key=lambda row: abs(row['strike'] - target_strike))
        contracts = shares // 100
        if contracts < 1:
            proposals.append({'symbol': symbol, 'spot': spot, 'shares': shares, 'status': 'fewer than 100 shares; cannot buy a whole contract'})
            continue
        premium = (best['mid'] or (best['bid'] + best['ask']) / 2) * 100 * contracts
        total_premium += premium
        proposals.append({'symbol': symbol, 'spot': spot, 'shares': shares, 'contracts': contracts, 'status': 'ok',
                          'expiration': best['expiration'], 'dte': round(_years_to(best['expiration'], today) * 365),
                          'strike': best['strike'], 'otm_pct': round((spot - best['strike']) / spot, 4),
                          'bid': best['bid'], 'ask': best['ask'], 'mid': best['mid'], 'iv': best.get('iv'), 'delta': best.get('delta'),
                          'theta': best.get('theta'), 'premium_cost': round(premium, 2)})
    return {'as_of': today.isoformat(), 'capital': capital, 'otm_pct': otm_pct, 'min_dte': min_dte,
           'total_premium_cost': round(total_premium, 2), 'premium_pct_of_capital': round(total_premium / capital, 4) if capital else None,
           'proposals': proposals}
