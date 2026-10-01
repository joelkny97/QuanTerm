"""Deterministic strategies shared by historical and incremental research."""

from .base import BaseStrategy, PairStrategy, Signal, StrategyRunner
from .trend import BuyAndHold, MovingAverageCross

__all__ = ["BaseStrategy", "PairStrategy", "Signal", "StrategyRunner", "BuyAndHold", "MovingAverageCross"]

from .technical import DonchianBreakout, BollingerMeanReversion, RSIMeanReversion
from .catalog import STRATEGIES, build_strategy

__all__ += ["DonchianBreakout", "BollingerMeanReversion", "RSIMeanReversion", "STRATEGIES", "build_strategy"]

from .pairs import PairMeanReversion, PAIR_STRATEGIES

__all__ += ["PairMeanReversion", "PAIR_STRATEGIES"]

from .builder import StrategyBuilder, CombinedStrategy, strategy_catalog

__all__ += ["StrategyBuilder", "CombinedStrategy", "strategy_catalog"]
