# Your strategies

Python modules in this folder are discovered by QuanTerm's Strategy SDK
(override the location with `QUANTERM_STRATEGY_PATH`). They appear in
**Research › Custom** and can be saved as backtestable strategies.

```bash
.venv/bin/quanterm-sdk new my_idea            # scaffold user_strategies/my_idea.py
.venv/bin/quanterm-sdk check my_idea:MyIdea   # shape, determinism, speed and lookahead checks
```

Contract (see `quanterm/sdk/__init__.py`):

- Subclass `quanterm.sdk.Strategy`, set `name`, define a nested `Params` dataclass.
- `signals(panel)` returns target weights in [0, 1] indexed by the primary
  instrument's dates, using only data up to each date.
- Optional `features(panel)` returns named series that research charts display.
- Optional `fit(panel)` estimates state from history before `signals` runs.
- Declare extra instruments you read in `universe = ("SPY",)`.
- Company data: `self.ctx.fundamentals("AAPL", panel.index)` gives point-in-time
  fundamentals and ratios (`pe_ttm`, `ps_ttm`, `pb`, `market_cap`, `revenue_growth_yoy`, …);
  `self.ctx.events("AAPL", panel.index)` gives earnings releases and other events with their
  reaction `session`. Both need `QUANTERM_SEC_USER_AGENT` for US companies.

Modules are trusted local code and run with the server's permissions. They are
never uploaded through the browser.
