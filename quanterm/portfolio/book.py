"""Single-symbol cash book using average-cost accounting.

Long-only by default. With ``allow_short=True`` the quantity may go negative:
short sales add their proceeds (net of fees) to cash, the short's market value may
not exceed equity (no leverage), the short's average price
is the net proceeds per share, covering realizes P&L against it, and a short
position pays dividends and accrues borrow cost. A fill never crosses zero; the
broker splits a long↔short flip into an exit and an entry.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import floor, isfinite

from quanterm.core.market import require_aware


@dataclass(frozen=True)
class Fill:
    symbol: str
    timestamp: datetime
    decision_time: datetime
    requested_quantity: int
    quantity: int
    price: float
    fee: float

    def __post_init__(self) -> None:
        require_aware(self.timestamp)
        require_aware(self.decision_time)
        if self.timestamp <= self.decision_time:
            raise ValueError("fill must occur strictly after its signal")
        if type(self.quantity) is not int or self.quantity == 0:
            raise ValueError("fill quantity must be a nonzero integer")
        if type(self.requested_quantity) is not int or self.quantity * self.requested_quantity <= 0 or abs(self.quantity) > abs(self.requested_quantity):
            raise ValueError("fill must match the requested side and not exceed its quantity")
        if not isfinite(self.price) or self.price <= 0 or not isfinite(self.fee) or self.fee < 0:
            raise ValueError("fill price and fee are invalid")


@dataclass(frozen=True)
class BookSnapshot:
    timestamp: datetime
    cash: float
    quantity: int
    mark: float
    equity: float
    cost_basis: float
    realized_pnl: float
    unrealized_pnl: float
    fees_paid: float
    dividends: float = 0.0
    borrow_paid: float = 0.0


class PortfolioBook:
    def __init__(self, symbol: str, initial_cash: float = 10000.0, *, allow_short: bool = False) -> None:
        if not symbol or not isfinite(initial_cash) or initial_cash <= 0:
            raise ValueError("symbol and finite positive initial_cash are required")
        self.symbol = symbol
        self.initial_cash = initial_cash
        self.cash = initial_cash
        self.quantity = 0
        self.cost_basis = 0.0
        self.realized_pnl = 0.0
        self.fees_paid = 0.0
        self.dividends = 0.0
        self.borrow_paid = 0.0
        self.allow_short = allow_short

    def apply_split(self, ratio: float, price: float) -> float:
        """Rescale shares on a split's ex-date; fractional shares are paid as cash in lieu at ``price``.

        Returns the cash paid in lieu. ``price`` is the post-split price used for the fraction.
        """
        if not isfinite(ratio) or ratio <= 0 or not isfinite(price) or price <= 0:
            raise ValueError("split ratio and price must be finite and positive")
        if self.quantity == 0:
            return 0.0
        total_cost = self.cost_basis * self.quantity
        shares = self.quantity * ratio
        # Round toward zero; the fraction (negative for a short) settles in cash.
        whole = floor(shares + 1e-9) if shares > 0 else -floor(-shares + 1e-9)
        fraction = shares - whole if abs(shares - whole) > 1e-9 else 0.0
        per_share = total_cost / shares
        cash = fraction * price
        self.cash += cash
        self.realized_pnl += fraction * (price - per_share)
        self.quantity = whole
        self.cost_basis = per_share if whole else 0.0
        return cash

    def accrue_borrow(self, rate: float, price: float) -> float:
        """Charge one period of borrow cost (``rate`` per period) on the short market value; returns the charge."""
        if self.quantity >= 0 or rate <= 0:
            return 0.0
        charge = -self.quantity * price * rate
        self.cash -= charge
        self.borrow_paid += charge
        return charge

    def apply_dividend(self, amount: float) -> float:
        """Credit (long) or charge (short) a cash dividend per share held before the ex-date; returns the cash."""
        if not isfinite(amount) or amount < 0:
            raise ValueError("dividend must be finite and nonnegative")
        cash = self.quantity * amount
        self.cash += cash
        self.dividends += cash
        return cash

    def apply_fill(self, fill: Fill) -> None:
        if fill.symbol != self.symbol:
            raise ValueError("fill symbol does not match book")
        after = self.quantity + fill.quantity
        if self.allow_short and (self.quantity < 0 or after < 0):
            self._apply_short_side(fill, after)
            return
        if fill.quantity > 0:
            cost = fill.quantity * fill.price + fill.fee
            if cost > self.cash + 1e-9:
                raise ValueError("insufficient cash")
            self.cost_basis = (self.cost_basis * self.quantity + cost) / (self.quantity + fill.quantity)
            self.cash = max(0.0, self.cash - cost)
        else:
            shares = -fill.quantity
            if shares > self.quantity:
                raise ValueError("short positions are not supported")
            if fill.fee > self.cash + shares * fill.price:
                raise ValueError("insufficient cash for sale fees")
            self.cash += shares * fill.price - fill.fee
            self.realized_pnl += shares * (fill.price - self.cost_basis) - fill.fee
        self.quantity += fill.quantity
        self.fees_paid += fill.fee
        if self.quantity == 0:
            self.cost_basis = 0.0

    def _apply_short_side(self, fill: Fill, after: int) -> None:
        if self.quantity > 0 or after > 0:
            raise ValueError("a fill cannot cross from long to short; split it into an exit and an entry")
        if fill.quantity < 0:  # open or add to a short
            proceeds = -fill.quantity * fill.price - fill.fee
            equity = self.cash + proceeds + after * fill.price
            # No leverage: short market value may not exceed equity (1% allowance for fees and slippage).
            if equity <= 0 or -after * fill.price > equity * 1.01:
                raise ValueError("insufficient equity for the short sale (short value may not exceed equity)")
            self.cost_basis = (self.cost_basis * -self.quantity + proceeds) / -after
            self.cash += proceeds
        else:  # cover
            cost = fill.quantity * fill.price + fill.fee
            if cost > self.cash + 1e-9:
                raise ValueError("insufficient cash to cover the short")
            self.cash = max(0.0, self.cash - cost)
            self.realized_pnl += fill.quantity * (self.cost_basis - fill.price) - fill.fee
        self.quantity = after
        self.fees_paid += fill.fee
        if self.quantity == 0:
            self.cost_basis = 0.0

    def mark(self, price: float, timestamp: datetime) -> BookSnapshot:
        require_aware(timestamp)
        if not isfinite(price) or price <= 0:
            raise ValueError("mark must be finite and positive")
        return BookSnapshot(
            timestamp, self.cash, self.quantity, price,
            self.cash + self.quantity * price, self.cost_basis,
            self.realized_pnl, self.quantity * (price - self.cost_basis), self.fees_paid,
            self.dividends, self.borrow_paid,
        )
