"""Earnings Drift — a QuanTerm SDK strategy. Run `quanterm-sdk check earnings_drift:EarningsDrift` after editing."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from quanterm.sdk import Panel, Strategy


class EarningsDrift(Strategy):
    name = "Earnings Drift"
    description = ("Post-earnings drift: after an earnings release the market rewards (a strong move on the "
                   "reaction session), buy at that close and hold for a fixed window, unless the stock is expensive.")

    @dataclass
    class Params:
        min_reaction: float = 0.02  # reaction-session return needed to enter
        hold: int = 20              # sessions to hold after entry
        max_pe: float = 60.0        # skip when trailing P/E is above this (0 disables)

    def features(self, panel: Panel):
        close = panel.close()
        fundamentals = self.ctx.fundamentals(panel.primary, panel.index)
        releases = self.ctx.events(panel.primary, panel.index, types=("earnings",))
        reaction = pd.Series(np.nan, index=close.index)
        if not releases.empty:
            moves = close.pct_change()
            for session in pd.to_datetime(releases["session"], utc=True):
                position = close.index.searchsorted(session)
                if position < len(close):
                    reaction.iloc[position] = moves.iloc[position]
        return {"reaction": reaction, "pe_ttm": fundamentals["pe_ttm"].reindex(close.index)}

    def signals(self, panel: Panel) -> pd.Series:
        f = self.features(panel)
        p = self.params
        cheap = (f["pe_ttm"] < p.max_pe) | f["pe_ttm"].isna() if p.max_pe > 0 else pd.Series(True, index=f["reaction"].index)
        entries = (f["reaction"] > p.min_reaction) & cheap
        # Hold for `hold` sessions from each entry close (the entry bar counts as the first).
        held = entries.astype(float).rolling(p.hold, min_periods=1).max()
        return held.fillna(0.0)
