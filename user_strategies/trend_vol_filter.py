"""Trend Vol Filter — a QuanTerm SDK strategy. Run `quanterm-sdk check trend_vol_filter:TrendVolFilter` after editing."""
from dataclasses import dataclass

import pandas as pd

from quanterm.sdk import Panel, Strategy


class TrendVolFilter(Strategy):
    name = "Trend Vol Filter"
    description = "Long when the fast average is above the slow average and volatility is contained."

    @dataclass
    class Params:
        fast: int = 20
        slow: int = 100
        vol_window: int = 20
        max_vol: float = 0.40

    def features(self, panel: Panel):
        close = panel.close()
        p = self.params
        return {
            "trend": close.rolling(p.fast).mean() / close.rolling(p.slow).mean() - 1,
            "vol": close.pct_change().rolling(p.vol_window).std() * 252 ** 0.5,
        }

    def signals(self, panel: Panel) -> pd.Series:
        f = self.features(panel)
        long = (f["trend"] > 0) & (f["vol"] < self.params.max_vol)
        # Undefined until every window has warmed up.
        return long.astype(float).where(f["trend"].notna() & f["vol"].notna())
