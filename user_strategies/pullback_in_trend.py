"""Pullback In Trend — a QuanTerm SDK strategy. Run `quanterm-sdk check pullback_in_trend:PullbackInTrend` after editing."""
from dataclasses import dataclass

import pandas as pd

from quanterm.sdk import Panel, Strategy


class PullbackInTrend(Strategy):
    name = "Pullback In Trend"
    description = "Buy short-term oversold dips while the long-term trend is up; exit when the dip recovers or the trend breaks."

    @dataclass
    class Params:
        trend: int = 100        # long-term trend filter (bars)
        rsi_window: int = 3     # short RSI to detect pullbacks
        entry_rsi: float = 20.0  # enter when RSI falls below this
        exit_rsi: float = 70.0   # exit when RSI recovers above this

    def features(self, panel: Panel):
        close = panel.close()
        p = self.params
        change = close.diff()
        gains = change.clip(lower=0).rolling(p.rsi_window).sum()
        losses = (-change.clip(upper=0)).rolling(p.rsi_window).sum()
        total = gains + losses
        return {
            "trend": close / close.rolling(p.trend).mean() - 1,
            "rsi": (100 * gains / total).where(total != 0, 50.0),
        }

    def signals(self, panel: Panel) -> pd.Series:
        f = self.features(panel)
        p = self.params
        ready = f["trend"].notna() & f["rsi"].notna()
        uptrend = f["trend"] > 0
        enter = uptrend & (f["rsi"] < p.entry_rsi)
        leave = ~uptrend | (f["rsi"] > p.exit_rsi)
        # Stateful: hold from an entry bar until the next exit bar.
        state = pd.Series(float("nan"), index=f["rsi"].index)
        state[enter] = 1.0
        state[leave & ~enter] = 0.0
        return state.ffill().fillna(0.0).where(ready)
