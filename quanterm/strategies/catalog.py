"""Shared strategy catalog for research, CLI and API callers."""
from .trend import BuyAndHold, MovingAverageCross
from .technical import DonchianBreakout, BollingerMeanReversion, RSIMeanReversion

STRATEGIES = ('buy_and_hold', 'moving_average', 'donchian', 'bollinger', 'rsi')


def build_strategy(config):
    if config.strategy == 'buy_and_hold':
        return BuyAndHold()
    if config.strategy == 'moving_average':
        return MovingAverageCross(config.fast, config.slow)
    if config.strategy == 'donchian':
        return DonchianBreakout(config.lookback)
    if config.strategy == 'bollinger':
        return BollingerMeanReversion(config.lookback, config.bollinger_entry, config.bollinger_exit)
    if config.strategy == 'rsi':
        return RSIMeanReversion(config.lookback, config.rsi_entry, config.rsi_exit)
    raise ValueError('unknown strategy; choose ' + ', '.join(STRATEGIES))
