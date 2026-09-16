from datetime import timedelta

import pytest

from quanterm.core.market import Bar
from quanterm.portfolio import Fill, PortfolioBook


def test_book_cash_cost_basis_and_realized_pnl_reconcile(bar: Bar) -> None:
    book = PortfolioBook("TEST", 100)
    book.apply_fill(Fill("TEST", bar.open_time, bar.open_time - timedelta(days=1), 5, 5, 10, 1))
    marked = book.mark(12, bar.close_time)
    assert marked.cash == 49
    assert marked.cost_basis == pytest.approx(10.2)
    assert marked.equity == 109
    assert marked.unrealized_pnl == pytest.approx(9)
    book.apply_fill(Fill("TEST", bar.close_time, bar.open_time, -3, -3, 12, 0.6))
    marked = book.mark(12, bar.close_time)
    assert marked.quantity == 2
    assert marked.cash == pytest.approx(84.4)
    assert marked.realized_pnl == pytest.approx(4.8)
    assert marked.equity == pytest.approx(100 + marked.realized_pnl + marked.unrealized_pnl)


def test_overspending_and_shorting_do_not_mutate_book(bar: Bar) -> None:
    book = PortfolioBook("TEST", 100)
    for quantity in (11, -1):
        with pytest.raises(ValueError):
            book.apply_fill(Fill("TEST", bar.open_time, bar.open_time - timedelta(days=1), quantity, quantity, 10, 0))
        assert book.cash == 100 and book.quantity == 0


def test_fill_cannot_use_its_own_decision_price(bar: Bar) -> None:
    with pytest.raises(ValueError, match="strictly after"):
        Fill("TEST", bar.open_time, bar.open_time, 1, 1, 10, 0)


def test_sale_fees_cannot_create_negative_cash(bar: Bar) -> None:
    book = PortfolioBook("TEST", 100)
    book.apply_fill(Fill("TEST", bar.open_time, bar.open_time - timedelta(days=1), 10, 10, 10, 0))
    with pytest.raises(ValueError, match="sale fees"):
        book.apply_fill(Fill("TEST", bar.close_time, bar.open_time, -1, -1, 10, 11))
    assert book.cash == 0 and book.quantity == 10
