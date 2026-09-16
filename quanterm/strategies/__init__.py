"""Deterministic strategies shared by historical and incremental research."""

from .base import BaseStrategy, Signal, StrategyRunner
from .trend import BuyAndHold, MovingAverageCross

__all__ = ["BaseStrategy", "Signal", "StrategyRunner", "BuyAndHold", "MovingAverageCross"]

from .technical import DonchianBreakout, BollingerMeanReversion, RSIMeanReversion
from .catalog import STRATEGIES, build_strategy

__all__ += ["DonchianBreakout", "BollingerMeanReversion", "RSIMeanReversion", "STRATEGIES", "build_strategy"]
