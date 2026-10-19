"""Value Momentum — a QuanTerm SDK portfolio strategy. Run `quanterm-sdk check value_momentum:ValueMomentum` after editing."""
from dataclasses import dataclass

import pandas as pd

from quanterm.sdk import Panel, PortfolioStrategy


class ValueMomentum(PortfolioStrategy):
    name = "Value Momentum"
    description = ("Rank the universe by 12-1 month momentum and by point-in-time earnings yield; "
                   "hold the top N on the blended rank, equally weighted.")

    @dataclass
    class Params:
        top_n: int = 5
        lookback: int = 252
        skip: int = 21
        value_weight: float = 0.5  # 0 = pure momentum, 1 = pure value

    def weights(self, panel: Panel) -> pd.DataFrame:
        p = self.params
        closes = pd.DataFrame({symbol: panel.close(symbol) for symbol in panel.symbols})
        momentum = closes.shift(p.skip) / closes.shift(p.lookback) - 1
        if p.value_weight > 0:
            # Earnings yield known at each session (filings count from the day after they were filed).
            value = pd.DataFrame({symbol: 1 / self.ctx.fundamentals(symbol, panel.index)['pe_ttm'] for symbol in panel.symbols})
            score = (1 - p.value_weight) * momentum.rank(axis=1, pct=True) + p.value_weight * value.rank(axis=1, pct=True)
        else:
            score = momentum.rank(axis=1, pct=True)
        chosen = (score.rank(axis=1, ascending=False, method="first") <= p.top_n).astype(float).where(score.notna(), 0.0)
        weights = chosen.div(chosen.sum(axis=1), axis=0)
        # No decision until enough names have both scores.
        return weights.where(score.notna().sum(axis=1) >= p.top_n)
