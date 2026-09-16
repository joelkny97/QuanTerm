"""Deterministic strategies shared by historical and incremental research."""

from .base import BaseStrategy, Signal, StrategyRunner
from .trend import BuyAndHold, MovingAverageCross

__all__ = ["BaseStrategy", "Signal", "StrategyRunner", "BuyAndHold", "MovingAverageCross"]
