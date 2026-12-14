"""Black–Scholes greeks, implied volatility and chain metrics on a synthetic chain with known answers."""
from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from quanterm.options.greeks import bsm, implied_vol
from quanterm.options.metrics import DEALER_CONVENTIONS, _net_dealer_gamma, chain_metrics

TODAY = date(2026, 1, 2)


def test_bsm_matches_textbook_values_and_parity() -> None:
    call = bsm(100, 100, 1, 0.2, rate=0.05)
    put = bsm(100, 100, 1, 0.2, rate=0.05, right='put')
    assert call['price'] == pytest.approx(10.4506, abs=1e-4) and put['price'] == pytest.approx(5.5735, abs=1e-4)
    assert call['delta'] == pytest.approx(0.6368, abs=1e-4) and put['delta'] == pytest.approx(-0.3632, abs=1e-4)
    assert call['gamma'] == pytest.approx(0.018762, abs=1e-6) and call['vega'] == pytest.approx(0.37524, abs=1e-5)
    assert call['theta'] == pytest.approx(-6.414 / 365, abs=1e-5)
    assert call['price'] - put['price'] == pytest.approx(100 - 100 * math.exp(-0.05))
    expired = bsm(110, 100, 0, 0.2, right='call')
    assert expired['price'] == 10 and expired['delta'] == 1 and expired['gamma'] == 0


def test_implied_vol_inverts_prices() -> None:
    for vol in (0.08, 0.35, 1.2):
        for strike in (70, 100, 140):
            price = bsm(100, strike, 0.5, vol, rate=0.03, right='put')['price']
            if price > 1e-6:
                assert implied_vol(price, 100, strike, 0.5, rate=0.03, right='put') == pytest.approx(vol, abs=1e-6)
    assert implied_vol(200, 100, 100, 1) is None, 'above the no-arbitrage bound'


def chain(spot: float, vols: dict, *, skew: float = 0.0, oi: float = 100.0, put_volume: float = 50.0) -> list:
    """Contracts priced with BSM; IV rises by ``skew`` per 1.0 of moneyness below the spot (puts richer)."""
    rows = []
    for days, vol in vols.items():
        expiry = (TODAY + timedelta(days=days)).isoformat()
        for strike in range(int(spot * 0.6), int(spot * 1.4) + 1, 5):
            iv = vol + skew * max(0.0, (spot - strike) / spot)
            for right in ('call', 'put'):
                greeks = bsm(spot, strike, days / 365, iv, rate=0.04, right=right)
                rows.append({'expiration': expiry, 'option_type': right, 'strike': float(strike), 'iv': iv, 'delta': greeks['delta'], 'gamma': greeks['gamma'],
                             'open_interest': oi, 'volume': put_volume if right == 'put' else 100.0})
    return rows


def test_flat_surface_metrics() -> None:
    metrics = chain_metrics(chain(100, {30: 0.2, 90: 0.2}), 100, today=TODAY)
    assert metrics['atm_iv_30'] == pytest.approx(0.2) and metrics['atm_iv_90'] == pytest.approx(0.2) and metrics['term_slope'] == pytest.approx(0)
    assert metrics['skew_25d'] == pytest.approx(0, abs=1e-12)
    assert metrics['put_call_volume'] == pytest.approx(0.5) and metrics['put_call_oi'] == pytest.approx(1.0)
    assert metrics['gamma_exposure'] == pytest.approx(0, abs=1e-6), 'equal call and put open interest cancel under the sign convention'


def test_dealer_gamma_matches_legacy_and_flips_with_convention() -> None:
    rows = chain(100, {30: 0.2, 90: 0.2})
    metrics = chain_metrics(rows, 100, today=TODAY)
    # Default convention equals the legacy field; balanced OI nets to zero gamma tilt and no flip.
    assert metrics['dealer_gamma_exposure'] == pytest.approx(metrics['gamma_exposure'])
    assert metrics['dealer_gamma_norm'] == pytest.approx(0.0, abs=1e-9)
    assert metrics['gamma_flip'] is None and metrics['spot_vs_flip'] is None
    mirror = chain_metrics(rows, 100, today=TODAY, convention='short_calls_long_puts')
    assert mirror['dealer_gamma_exposure'] == pytest.approx(-metrics['dealer_gamma_exposure'])


def test_gamma_flip_found_when_calls_and_puts_dominate_opposite_wings() -> None:
    expiry = (TODAY + timedelta(days=30)).isoformat()
    rows = []
    for strike in range(70, 131, 5):
        for right in ('call', 'put'):
            # Puts stacked below spot, calls above: dealers short gamma below the flip, long above it.
            oi = (300.0 if right == 'put' else 20.0) if strike < 100 else (300.0 if right == 'call' else 20.0)
            rows.append({'expiration': expiry, 'option_type': right, 'strike': float(strike), 'iv': 0.25, 'open_interest': oi, 'volume': 1.0})
    metrics = chain_metrics(rows, 100, today=TODAY)
    assert metrics['gamma_flip'] is not None and 85 < metrics['gamma_flip'] < 115, 'flip sits inside the scanned band'
    assert -1.0 <= metrics['dealer_gamma_norm'] <= 1.0
    assert metrics['spot_vs_flip'] == pytest.approx((100 - metrics['gamma_flip']) / 100)
    # Below the flip dealers are net short gamma (the regime to avoid); above it, net long.
    assert _net_dealer_gamma(rows, metrics['gamma_flip'] - 5, TODAY, 0.04, DEALER_CONVENTIONS['long_calls_short_puts']) < 0
    assert _net_dealer_gamma(rows, metrics['gamma_flip'] + 5, TODAY, 0.04, DEALER_CONVENTIONS['long_calls_short_puts']) > 0


def test_term_structure_skew_and_interpolation() -> None:
    metrics = chain_metrics(chain(100, {20: 0.30, 60: 0.25, 120: 0.22}, skew=0.5), 100, today=TODAY)
    # 30 days sits between 20 and 60 days: interpolated in total variance.
    expected = math.sqrt((0.30 ** 2 * 20 + (0.25 ** 2 * 60 - 0.30 ** 2 * 20) * (30 - 20) / 40) / 30)
    assert metrics['atm_iv_30'] == pytest.approx(expected, rel=1e-6)
    assert metrics['term_slope'] < 0, 'inverted term structure'
    assert metrics['skew_25d'] > 0.02, 'puts carry the skew'


def test_expired_contracts_and_missing_greeks_are_handled() -> None:
    rows = chain(100, {30: 0.2})
    for row in rows:
        row['gamma'] = 0.0  # provider omitted greeks: recomputed from IV
    rows.append({'expiration': (TODAY - timedelta(days=1)).isoformat(), 'option_type': 'call', 'strike': 100.0, 'iv': 0.9, 'open_interest': 1e6, 'volume': 1e6})
    metrics = chain_metrics(rows, 100, today=TODAY)
    assert metrics['atm_iv_30'] == pytest.approx(0.2) and metrics['put_call_volume'] == pytest.approx(0.5), 'expired contracts are ignored'


def test_position_greeks_for_stocks_and_options_and_a_covered_call() -> None:
    from datetime import datetime, timezone
    from quanterm.portfolio.greeks import position_greeks, summarize_greeks
    now = datetime(2026, 1, 2, 21, 0, tzinfo=timezone.utc)  # 16:00 New York
    years = 182 / 365
    call_price = bsm(100, 105, years, 0.3, rate=0.04)['price']
    stock = {'kind': 'stock', 'symbol': 'ACME', 'quantity': '100', 'multiplier': '1', 'mark': '100'}
    short_call = {'kind': 'option', 'symbol': 'ACME-C105', 'underlying': 'ACME', 'right': 'call', 'strike': '105', 'expiry': '2026-07-03',
                  'quantity': '-1', 'multiplier': '100', 'mark': str(call_price)}
    alone = position_greeks(short_call, underlying_price=100, now=now)
    expected = bsm(100, 105, years, 0.3, rate=0.04)
    assert alone['iv'] == pytest.approx(0.3, abs=1e-4)
    assert alone['dollar_delta'] == pytest.approx(-expected['delta'] * 100 * 100, rel=1e-3)
    assert alone['vega'] == pytest.approx(-expected['vega'] * 100, rel=1e-3) and alone['theta'] > 0, 'short options earn time decay'
    book = summarize_greeks([stock, short_call], latest=lambda symbol: None, now=now)
    acme = book['by_underlying'][0]
    assert acme['underlying'] == 'ACME' and 0 < acme['dollar_delta'] < 10000, 'covered call: less delta than the shares alone'
    assert book['totals']['gamma_1pct'] < 0 and book['positions'][1]['greeks']['status'] == 'ok'
    orphan = summarize_greeks([short_call], latest=lambda symbol: None, now=now)
    assert orphan['positions'][0]['greeks']['status'] == 'no quote for ACME'
    quoted = summarize_greeks([short_call], latest=lambda symbol: {'price': 100.0}, now=now)
    assert quoted['positions'][0]['greeks']['status'] == 'ok'
