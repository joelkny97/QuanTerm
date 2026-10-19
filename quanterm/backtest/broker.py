"""Reference next-open execution with integer shares and proportional costs.

Long-only by default. With ``allow_short`` (and a book that allows it), negative
target weights open shorts sized to ``|weight| × equity``; a flip between long
and short executes as an exit fill followed by an entry fill.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from math import ceil, floor, isfinite
from typing import List, Optional, Union

from quanterm.core.market import Bar
from quanterm.portfolio import Fill, PortfolioBook
from quanterm.strategies.base import Signal


class BaseBroker(ABC):
    @abstractmethod
    def rebalance(self, book: PortfolioBook, bar: Bar, signal: Signal) -> Union[None, Fill, List[Fill]]:
        raise NotImplementedError


class NextOpenBroker(BaseBroker):
    def __init__(self, commission_bps: float = 0.0, slippage_bps: float = 0.0, max_weight: float = 1.0, *, allow_short: bool = False) -> None:
        if not all(isfinite(x) and 0 <= x < 10000 for x in (commission_bps, slippage_bps)):
            raise ValueError("cost basis points must be finite and in [0, 10000)")
        if not isfinite(max_weight) or not 0 <= max_weight <= 1:
            raise ValueError("max_weight must be in [0, 1]")
        self.commission_bps = commission_bps
        self.slippage_bps = slippage_bps
        self.max_weight = max_weight
        self.allow_short = allow_short
        self.ignored_shorts = 0

    def rebalance(self, book: PortfolioBook, bar: Bar, signal: Signal) -> Union[None, Fill, List[Fill]]:
        if signal.symbol != bar.symbol or book.symbol != bar.symbol:
            raise ValueError("signal, bar and book symbols must match")
        if signal.decision_time >= bar.open_time:
            raise ValueError("signal was not available before this session opened")
        weight = signal.target_weight
        if weight < 0 and not (self.allow_short and book.allow_short):
            self.ignored_shorts += 1
            weight = 0.0
        weight = max(-self.max_weight, min(weight, self.max_weight))
        if book.quantity >= 0 and weight >= 0:
            return self._long(book, bar, signal, weight)
        fills: List[Fill] = []
        if book.quantity > 0:  # long → short: exit the long first
            exit_fill = self._long(book, bar, signal, 0.0)
            if exit_fill:
                fills.append(exit_fill)
        if book.quantity < 0 and weight >= 0:  # short → flat or long: cover first
            cover = self._order(book, bar, signal, -book.quantity, -book.quantity)
            if cover:
                fills.append(cover)
            if weight > 0 and book.quantity == 0:
                entry = self._long(book, bar, signal, weight)
                if entry:
                    fills.append(entry)
        elif weight < 0:
            equity = book.cash + book.quantity * bar.open
            target = -floor(-weight * equity / bar.open)
            requested = target - book.quantity
            if requested:
                order = self._order(book, bar, signal, requested, requested if requested < 0 else min(requested, -book.quantity))
                if order:
                    fills.append(order)
        return fills or None

    def _order(self, book: PortfolioBook, bar: Bar, signal: Signal, requested: int, quantity: int) -> Optional[Fill]:
        """Short-side order at the open: sells fill below it, buys (covers) above it, both after slippage."""
        price = bar.open * (1 + (1 if quantity > 0 else -1) * self.slippage_bps / 10000)
        if quantity > 0:  # covers must be affordable
            quantity = min(quantity, floor(book.cash / (price * (1 + self.commission_bps / 10000))))
        if quantity == 0:
            return None
        fill = Fill(bar.symbol, bar.open_time, signal.decision_time, requested, quantity, price, abs(quantity) * price * self.commission_bps / 10000)
        book.apply_fill(fill)
        return fill

    def _long(self, book: PortfolioBook, bar: Bar, signal: Signal, weight: float) -> Optional[Fill]:
        """Long-side rebalance (unchanged reference math): buys capped by cash and weight after costs."""
        equity = book.cash + book.quantity * bar.open
        requested = floor(weight * equity / bar.open) - book.quantity
        if requested == 0:
            return None
        price = bar.open * (1 + (1 if requested > 0 else -1) * self.slippage_bps / 10000)
        quantity = requested
        if quantity > 0:
            per_share = price * (1 + self.commission_bps / 10000)
            affordable = floor(book.cash / per_share)
            capped = floor((weight * equity - book.quantity * bar.open) / (bar.open + weight * (per_share - bar.open)))
            quantity = min(quantity, affordable, capped)
        else:
            proceeds = price * (1 - self.commission_bps / 10000)
            # Costs reduce NAV, so a constrained sale can require another share.
            requested = -ceil((book.quantity * bar.open - weight * equity) / (bar.open - weight * (bar.open - proceeds)))
            # Floating-point rounding (e.g. q·p/p = q + ε) must never turn an exit into a short sale.
            requested = max(requested, -book.quantity)
            quantity = requested
        if quantity == 0:
            return None
        fill = Fill(
            bar.symbol, bar.open_time, signal.decision_time, requested, quantity,
            price, abs(quantity) * price * self.commission_bps / 10000,
        )
        book.apply_fill(fill)
        return fill
