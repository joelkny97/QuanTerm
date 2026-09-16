"""Long-only completed-bar strategies; fills belong to the broker."""
from collections import deque
from math import isfinite
from statistics import mean, pstdev

from .base import BaseStrategy, Signal


class TechnicalStrategy(BaseStrategy):
    def __init__(self, kind, lookback=20, entry=2.0, exit=0.0):
        if kind not in ('donchian', 'bollinger', 'rsi'):
            raise ValueError('unknown technical strategy')
        if type(lookback) is not int or lookback < 2:
            raise ValueError('lookback must be an integer >= 2')
        if not all(isfinite(x) for x in (entry, exit)):
            raise ValueError('thresholds must be finite')
        if kind == 'bollinger' and not 0 <= exit < entry:
            raise ValueError('Bollinger requires 0 <= exit < entry')
        if kind == 'rsi' and not 0 <= entry < exit <= 100:
            raise ValueError('RSI requires 0 <= entry < exit <= 100')
        self.kind, self.lookback, self.entry, self.exit = kind, lookback, entry, exit
        self.reset()

    def reset(self):
        self.history = deque(maxlen=self.lookback)
        self.weight = 0.0

    def on_bar(self, bar):
        # Evaluate against prior bars before appending the current bar.
        signal = None
        if len(self.history) == self.lookback:
            closes = [b.close for b in self.history]
            if self.kind == 'donchian':
                if bar.close > max(b.high for b in self.history):
                    self.weight = 1.0
                elif bar.close < min(b.low for b in self.history):
                    self.weight = 0.0
            elif self.kind == 'bollinger':
                center, std = mean(closes), pstdev(closes)
                if std > 0:
                    z = (bar.close - center) / std
                    if z < -self.entry:
                        self.weight = 1.0
                    elif z >= -self.exit:
                        self.weight = 0.0
            else:
                prices = closes + [bar.close]
                changes = [b - a for a, b in zip(prices, prices[1:])]
                gain = sum(max(x, 0) for x in changes)
                loss = sum(max(-x, 0) for x in changes)
                rsi = 100 * gain / (gain + loss) if gain + loss else 50.0
                if rsi <= self.entry:
                    self.weight = 1.0
                elif rsi >= self.exit:
                    self.weight = 0.0
            signal = Signal(bar.symbol, bar.available_time, self.weight, self.kind)
        self.history.append(bar)
        return signal


class DonchianBreakout(TechnicalStrategy):
    def __init__(self, lookback=20):
        super().__init__('donchian', lookback)


class BollingerMeanReversion(TechnicalStrategy):
    def __init__(self, lookback=20, entry=2.0, exit=0.0):
        super().__init__('bollinger', lookback, entry, exit)


class RSIMeanReversion(TechnicalStrategy):
    """Simple rolling gains/losses RSI, not Wilder exponential smoothing."""
    def __init__(self, lookback=14, entry=30.0, exit=70.0):
        super().__init__('rsi', lookback, entry, exit)
