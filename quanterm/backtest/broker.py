"""Reference next-open execution with integer shares and proportional costs."""
from __future__ import annotations

from abc import ABC, abstractmethod
from math import ceil, floor, isfinite
from typing import Optional

from quanterm.core.market import Bar
from quanterm.portfolio import Fill, PortfolioBook
from quanterm.strategies.base import Signal


class BaseBroker(ABC):
    @abstractmethod
    def rebalance(self, book: PortfolioBook, bar: Bar, signal: Signal) -> Optional[Fill]:
        raise NotImplementedError


class NextOpenBroker(BaseBroker):
    def __init__(self, commission_bps: float = 0.0, slippage_bps: float = 0.0, max_weight: float = 1.0) -> None:
        if not all(isfinite(x) and 0 <= x < 10000 for x in (commission_bps, slippage_bps)):
            raise ValueError("cost basis points must be finite and in [0, 10000)")
        if not isfinite(max_weight) or not 0 <= max_weight <= 1:
            raise ValueError("max_weight must be in [0, 1]")
        self.commission_bps = commission_bps
        self.slippage_bps = slippage_bps
        self.max_weight = max_weight

    def rebalance(self, book: PortfolioBook, bar: Bar, signal: Signal) -> Optional[Fill]:
        if signal.symbol != bar.symbol or book.symbol != bar.symbol:
            raise ValueError("signal, bar and book symbols must match")
        if signal.decision_time >= bar.open_time:
            raise ValueError("signal was not available before this session opened")
        weight = min(signal.target_weight, self.max_weight)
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
