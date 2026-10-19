"""Short selling: book accounting, broker flips, borrow cost and strategy opt-in."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from quanterm.backtest import NextOpenBroker
from quanterm.core.market import Bar
from quanterm.portfolio import Fill, PortfolioBook
from quanterm.research import ResearchConfig, research_backtest
from quanterm.strategies.base import Signal

OPEN = datetime(2026, 1, 6, 14, 30, tzinfo=timezone.utc)


def fill(quantity: int, price: float, fee: float = 0.0, day: int = 0) -> Fill:
    when = OPEN + timedelta(days=day)
    return Fill('TEST', when, when - timedelta(hours=1), quantity, quantity, price, fee)


def bar(price: float, day: int = 0) -> Bar:
    opened = OPEN + timedelta(days=day)
    return Bar('TEST', opened, opened + timedelta(hours=6, minutes=30), opened + timedelta(hours=6, minutes=30), price, price * 1.01, price * 0.99, price, 1000)


def test_short_sale_cover_and_pnl_reconcile() -> None:
    book = PortfolioBook('TEST', 1000, allow_short=True)
    book.apply_fill(fill(-10, 50, fee=1))
    assert book.quantity == -10 and book.cash == pytest.approx(1499) and book.cost_basis == pytest.approx(49.9)
    marked = book.mark(40, OPEN + timedelta(hours=7))
    assert marked.equity == pytest.approx(1099) and marked.unrealized_pnl == pytest.approx(99)
    book.apply_fill(fill(10, 40, fee=1, day=1))
    assert book.quantity == 0 and book.realized_pnl == pytest.approx(98) and book.cash == pytest.approx(1098)
    assert book.fees_paid == pytest.approx(2)


def test_short_pays_dividends_accrues_borrow_and_splits_toward_zero() -> None:
    book = PortfolioBook('TEST', 1000, allow_short=True)
    book.apply_fill(fill(-3, 50))
    book.apply_dividend(1.0)
    assert book.cash == pytest.approx(1147) and book.dividends == pytest.approx(-3)
    assert book.accrue_borrow(0.001, 50) == pytest.approx(0.15) and book.borrow_paid == pytest.approx(0.15)
    paid = book.apply_split(1.5, 33.0)  # −3 × 1.5 = −4.5 → −4 shares, the half share settles in cash
    assert book.quantity == -4 and paid == pytest.approx(-16.5)


def test_short_rules_are_enforced() -> None:
    with pytest.raises(ValueError, match='short positions are not supported'):
        PortfolioBook('TEST', 100).apply_fill(fill(-1, 10))
    book = PortfolioBook('TEST', 1000, allow_short=True)
    book.apply_fill(fill(5, 10))
    with pytest.raises(ValueError, match='cannot cross'):
        book.apply_fill(fill(-10, 10))
    flat = PortfolioBook('TEST', 100, allow_short=True)
    flat.apply_fill(fill(-10, 10))
    with pytest.raises(ValueError, match='insufficient equity'):
        flat.apply_fill(fill(-1000, 10))


def test_broker_flips_long_to_short_as_exit_then_entry() -> None:
    book = PortfolioBook('TEST', 1000, allow_short=True)
    broker = NextOpenBroker(allow_short=True)
    signal = lambda weight, day: Signal('TEST', OPEN + timedelta(days=day) - timedelta(hours=1), weight, 'test')
    assert broker.rebalance(book, bar(10, 0), signal(1.0, 0)).quantity == 100
    fills = broker.rebalance(book, bar(10, 1), signal(-0.5, 1))
    assert [f.quantity for f in fills] == [-100, -50] and book.quantity == -50
    covered = broker.rebalance(book, bar(8, 2), signal(0.5, 2))
    assert [f.quantity for f in covered][0] == 50 and book.quantity > 0
    long_only = NextOpenBroker()
    plain = PortfolioBook('TEST', 1000)
    assert long_only.rebalance(plain, bar(10), signal(-1.0, 0)) is None and long_only.ignored_shorts == 1


def falling(n: int = 300) -> list[dict]:
    close = 100 * np.exp(np.cumsum(np.full(n, -0.002)))
    days = pd.bdate_range('2024-01-01', periods=n)
    return [dict(symbol='SYN', timestamp=d.date().isoformat(), open=c, high=c * 1.002, low=c * 0.998, close=c, volume=1000.0) for d, c in zip(days, close)]


SHORT_TREND = {'kind': 'pipeline', 'blocks': [
    {'id': 'fast', 'op': 'sma', 'input': 'close', 'params': {'window': 5}}, {'id': 'slow', 'op': 'sma', 'input': 'close', 'params': {'window': 20}},
    {'id': 'up', 'op': 'gt', 'input': 'fast', 'params': {'other': 'slow'}}, {'id': 'down', 'op': 'lt', 'input': 'fast', 'params': {'other': 'slow'}}],
    'signal': {'entry': 'up', 'short_entry': 'down', 'mode': 'state'}}


def test_short_strategy_profits_in_a_falling_market_only_when_enabled() -> None:
    data = falling()
    enabled = research_backtest(data, ResearchConfig('SYN', strategy_definition=SHORT_TREND, allow_short=True))
    disabled = research_backtest(data, ResearchConfig('SYN', strategy_definition=SHORT_TREND))
    assert enabled['metrics']['total_return'] > 0.3 and enabled['metrics']['short_exposure'] > 0.9
    assert enabled['fills'][0]['quantity'] < 0 and enabled['fills'][0]['position_after'] == enabled['fills'][0]['quantity'], 'first fill opens a short' 
    assert disabled['metrics']['total_return'] == 0 and disabled['metrics']['ignored_shorts'] > 0
    assert any('treated as flat' in note for note in disabled['manifest']['assumptions'])
    costly = research_backtest(data, ResearchConfig('SYN', strategy_definition=SHORT_TREND, allow_short=True, borrow_bps=500))
    assert 0 < costly['metrics']['borrow_paid'] and costly['metrics']['total_return'] < enabled['metrics']['total_return']


def test_event_mode_long_short_state_machine() -> None:
    from quanterm.research import blocks
    pipeline = blocks.validate({'blocks': [
        {'id': 'z', 'op': 'zscore', 'input': 'close', 'params': {'window': 3}},
        {'id': 'dip', 'op': 'lt', 'input': 'z', 'params': {'value': -1}}, {'id': 'rich', 'op': 'gt', 'input': 'z', 'params': {'value': 1}},
        {'id': 'calm', 'op': 'between', 'input': 'z', 'params': {'low': -0.2, 'high': 0.2}}],
        'signal': {'entry': 'dip', 'exit': 'calm', 'short_entry': 'rich', 'short_exit': 'calm', 'mode': 'event'}})
    values = pd.DataFrame({'dip': [False, True, False, False, False, False], 'rich': [False, False, False, True, False, False],
                           'calm': [False, False, True, False, False, True], 'z': [0.0] * 6})
    assert blocks.positions(pipeline, values).tolist() == [0.0, 1.0, 0.0, -1.0, -1.0, 0.0]
    with pytest.raises(ValueError, match='both short_entry and short_exit'):
        blocks.validate({**pipeline, 'signal': {'entry': 'dip', 'exit': 'calm', 'short_entry': 'rich', 'mode': 'event'}})


def test_sdk_strategies_short_only_when_they_declare_it(tmp_path, monkeypatch) -> None:
    import textwrap
    from quanterm.sdk import loader
    from quanterm.sdk.check import check
    source = '''
        from quanterm.sdk import Panel, Strategy

        class Bear{flag}(Strategy):
            name = "bear"
            allow_short = {flag}

            def signals(self, panel: Panel):
                close = panel.close()
                trend = close.rolling(10).mean()
                return (-(close < trend).astype(float)).where(trend.notna())
    '''
    folder = tmp_path / 'strategies'
    folder.mkdir()
    for flag in (True, False):
        (folder / f'bear{flag}.py').write_text(textwrap.dedent(source.replace('{flag}', str(flag))))
    monkeypatch.setenv('QUANTERM_STRATEGY_PATH', str(folder))
    loader.discover(reload=True)
    data = falling()
    declared = research_backtest(data, ResearchConfig('SYN', strategy_definition={'kind': 'custom', 'key': 'bearTrue:BearTrue'}, allow_short=True))
    assert declared['metrics']['short_exposure'] > 0.9 and declared['metrics']['total_return'] > 0.3
    undeclared = research_backtest(data, ResearchConfig('SYN', strategy_definition={'kind': 'custom', 'key': 'bearFalse:BearFalse'}, allow_short=True))
    assert undeclared['metrics']['short_exposure'] == 0, 'weights are clamped to [0, 1] without allow_short'
    assert check(loader.get('bearTrue:BearTrue'))['passed']
    range_check = {item['name']: item for item in check(loader.get('bearFalse:BearFalse'))['checks']}['range']
    assert not range_check['passed'] and 'allow_short' in range_check['detail']
