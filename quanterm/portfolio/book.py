"""Single-symbol, long-only cash book using average-cost accounting."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite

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


class PortfolioBook:
    def __init__(self, symbol: str, initial_cash: float = 10000.0) -> None:
        if not symbol or not isfinite(initial_cash) or initial_cash <= 0:
            raise ValueError("symbol and finite positive initial_cash are required")
        self.symbol = symbol
        self.initial_cash = initial_cash
        self.cash = initial_cash
        self.quantity = 0
        self.cost_basis = 0.0
        self.realized_pnl = 0.0
        self.fees_paid = 0.0

    def apply_fill(self, fill: Fill) -> None:
        if fill.symbol != self.symbol:
            raise ValueError("fill symbol does not match book")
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

    def mark(self, price: float, timestamp: datetime) -> BookSnapshot:
        require_aware(timestamp)
        if not isfinite(price) or price <= 0:
            raise ValueError("mark must be finite and positive")
        return BookSnapshot(
            timestamp, self.cash, self.quantity, price,
            self.cash + self.quantity * price, self.cost_basis,
            self.realized_pnl, self.quantity * (price - self.cost_basis), self.fees_paid,
        )
