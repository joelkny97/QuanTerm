# From idea to tested strategy

This is a practical walkthrough of the loop a quant runs on QuanTerm: get data, explore
it, write a hypothesis down as a strategy, try to break it, and only then trust it.
Each step lists the UI route and, where one exists, the code or CLI equivalent.

## 0. Start the platform

```bash
# Terminal 1 — API
QUANTERM_DB_PATH=artifacts/quanterm.sqlite3 .venv/bin/python -m flask --app services.api run --port 5001
# Terminal 2 — live prices for the Markets home (optional for research)
.venv/bin/python -m services.stream.server
# Terminal 3 — UI on http://localhost:3000
cd frontend && npm run dev
```

If `.venv/bin/quanterm-sdk` is missing, run `.venv/bin/pip install -e .` once, or use
`.venv/bin/python -m quanterm.sdk` in its place.

## 1. Get data

| Need | UI | Code / CLI |
|---|---|---|
| Daily stock/ETF/index/FX/crypto history | **Data › Historical**, or the command bar `HIST AAPL` | `.venv/bin/python -m quanterm.cli.data fetch AAPL MSFT --start 2000-01-01` (cached; splits and dividends included) |
| Fundamentals & valuation (point-in-time) | **Data › Fundamentals** (`FA AAPL`) | `quanterm-data fundamentals AAPL --daily --out data/aapl-fa.csv` |
| Earnings & corporate events | **Data › Events** (`EVT AAPL`) | `quanterm-data events AAPL --types earnings` |
| Macro series (rates, CPI, spreads) | **Data › Connectors › FRED** (set `FRED_API_KEY`) | `quanterm/feeds/connectors.py` |
| Crypto | **Data › Connectors › Crypto** (CCXT) | same |
| Your own CSV/Excel/URL | **Data › Connectors › File / URL** (browser upload ≤ 900 KB, URL ≤ 25 MB) | — |

Use at least 5–10 years for daily strategies so the test covers more than one market regime.
Check the **Data quality** panel (or `quanterm-data check file.csv`) before trusting a dataset;
see [the market data engine](market-data-engine.md) for how splits and dividends are handled.
The research lab fetches history itself when you press **Fetch daily history**, and saves it
as a dataset so the run can be reproduced.

## 2. Explore before you build (Research › Statistics)

Ask what kind of behaviour the series has before choosing a strategy family:

- **Autocorrelation** of returns: positive suggests momentum, negative suggests short-term mean reversion.
- **Hurst exponent**: above 0.5 trends, below 0.5 mean-reverts.
- **Stationarity (ADF)**: needed before trading a level, such as a spread or z-score, back to its mean.
- **Cointegration + half-life** for pairs (`RS KO PEP` in the command bar): a short half-life means faster round trips.
- **Factor regression** against SPY or another benchmark: separates alpha from repackaged beta.
- **Correlation clusters** across a universe: which names are really the same bet.

Write the hypothesis down in one sentence, for example "MSFT mean-reverts over 2–5 days
when its long-term trend is up". Each later step tests that sentence.

## 3. Prototype the signal (Research › Rules builder)

Chain blocks without writing code: transforms (SMA, EMA, RSI, z-score, Bollinger %B,
volatility, rank, momentum), cross-asset blocks (ratio, OLS spread, beta, correlation,
an external FRED series), arithmetic, conditions (crosses above, between, …) and logic.
Every block is causal, so a value at bar t uses only bars up to t.

Read the diagnostics, not just the equity curve:

- **Forward returns after entries vs baseline** at several horizons. The edge is the gap between them.
- **Hit rate** and the **return histogram**: is the result one outlier or many small wins?
- **Decay curve**: how long the edge lasts, which tells you the holding period.
- **IC / rank IC** of the score against next-bar returns. Around 0.02–0.05 is realistic for a daily single-name signal.
- **Exposure and turnover**: high turnover means costs will dominate.

## 4. Write it as code (Strategy SDK)

Move to code once the rules builder can't express the idea (state machines, custom maths,
fitted parameters, ML models).

```bash
.venv/bin/python -m quanterm.sdk new my_idea          # scaffolds user_strategies/my_idea.py
.venv/bin/python -m quanterm.sdk check my_idea:MyIdea # shape, determinism, speed, lookahead
```

The contract: `signals(panel)` returns a target weight in [0, 1] per date, using data up
to that date only. `features()` series are charted in **Research › Custom code**, and
`fit()` lets you estimate state from history. The `no lookahead` check re-runs the
strategy on truncated history and fails if past weights change. Treat a failure as a
bug, never as noise.

`user_strategies/pullback_in_trend.py` is a worked example: buy 3-day RSI dips while
price is above its 100-day average, and exit on recovery or when the trend breaks.

## 5. Try to break it

The lab script runs the standard battery against any SDK strategy:

```bash
.venv/bin/python scripts/strategy_lab.py pullback_in_trend:PullbackInTrend \
    data/msft.csv data/yahoo_history.csv \
    --split 2025-01-01 --grid '{"entry_rsi": [10, 20, 30], "exit_rsi": [55, 70, 85]}'
```

| Step | Question | Kill criterion |
|---|---|---|
| 1 Baseline | Does it beat buy-and-hold on a risk-adjusted basis? | Lower Sharpe with no drawdown benefit |
| 2 Cost sensitivity | Does the edge survive 0 → 5 → 20 bps? | Positive only at 0 bps |
| 3 In-sample sweep | Is performance smooth across neighbouring parameters? | One lucky cell surrounded by losers |
| 4 Held-out period | Does the in-sample winner hold up on unseen data? | Out-of-sample Sharpe collapses |
| 5 Other instruments | Does it work on related names? | Works only on the one you tuned on |

The example strategy fails steps 1, 2 and 4 on MSFT for 2023–2025: −9.9% against +110%
buy-and-hold, already negative before costs, and the in-sample winner has a Sharpe of
0.00 on the held-out 2025 data. That is a successful research outcome. The idea was
rejected cheaply, before any money was at risk.

Rules worth keeping:

- Decide the split date **before** looking at results, and only look at the held-out period once per idea.
- Count every variant you tried. The more you test, the higher a Sharpe has to be before it means anything.
- Prefer few parameters with round values. If `entry_rsi=17` works but 15 and 20 don't, it isn't real.

## 6. ML signals (Research › ML model)

Pick features from rule blocks, then a label:

- `direction`: up over the horizon.
- `forward_return`: regression on the forward return.
- `triple_barrier`: profit target hit before the stop.

Then pick a scikit-learn model and **walk-forward** or **purged k-fold + embargo**
validation, which purges label overlap so the folds don't leak. Judge the out-of-fold
metrics against the baseline hit rate. **Backtest as strategy →** turns the registered
model into a tradeable strategy, and SDK code can load it with `self.ctx.load_model(id)`.

## 7. Full backtest (Backtest page, `BT MSFT`)

**Send to backtest →** from any research mode, or pick a saved strategy under
**Strategies**. The engine fills at the next session's open, uses integer shares, charges
commission and slippage, compares against a cost-matched buy-and-hold, and records an
input SHA-256 so every report can be reproduced. Pair ideas (`Pair OLS spread` /
`log-ratio mean reversion`) use the **paper backtest** with a simulated order book.

## 7b. Portfolio backtests (Backtest › Portfolio backtest, `PBT`)

Cross-sectional ideas (rank a universe, hold the best N) run as portfolio backtests:
built-in equal weight, momentum (with an optional short leg), low volatility and inverse
volatility, or an SDK `PortfolioStrategy` that returns weights per session and symbol and
may read point-in-time fundamentals through `self.ctx.fundamentals` (see
`user_strategies/value_momentum.py`). Rebalances happen at period-end closes and fill at the
next open; the report shows equity versus a benchmark, latest weights, holdings at each
rebalance and P&L by name (which reconciles exactly to the equity change).

**Survivorship bias:** a universe of today's winners makes every strategy look good. Prefer a
universe you could have chosen at the start date (e.g. an index's members as of then).

## 7c. Optimize the mix (Research › Portfolio)

Once you have a universe, the **Portfolio** mode of the Research lab runs the **frontier optimizer**
on the lab's instruments (up to 30, one market). A finished portfolio backtest links straight to it with
**Optimize on frontier →**, which carries over the universe, the dates and the backtest's latest weights
(plotted as **Your portfolio**).

- **Random portfolios**: thousands of random fully invested weightings (Dirichlet draws when long-only,
  projected onto your min/max weight bounds) plotted by volatility and expected return and coloured by
  Sharpe ratio. The classic Monte Carlo picture of what mixes are possible.
- **Efficient frontier**: the minimum variance for each target return, solved exactly (SLSQP), from the
  minimum-variance portfolio up to the highest return the bounds allow, plus the **maximum-Sharpe**
  (tangency) portfolio and the capital market line through the risk-free rate. The optimizer's Sharpe is
  never below the best random draw's; the gap shows how much random search misses.
- **Robust estimates**: expected returns are James-Stein shrunk toward their average and the covariance is
  Ledoit-Wolf shrunk (switch to the historical mean or sample covariance to see how much the textbook inputs
  move the answer). Expected returns are the least reliable input; a note says when the sample cannot tell
  the assets' returns apart.
- **Holdout**: estimates use the first 75% of the common sessions (adjustable); the minimum-variance,
  maximum-Sharpe, equal-weight, best-random and your own portfolio are then scored on the held-out rest.
  If equal weight beats the maximum-Sharpe mix there, the estimated returns did not persist, which is
  common. Holdout weights are constant-mix without costs; use the portfolio backtest for schedules and fees.
- **Fresh data**: history that is stale (provider down) or behind today is fetched again with the cache
  bypassed; still behind fails unless `allow_stale_data`.

API: `POST /v1/research/frontier` (`{instruments, start, end, simulations, max_weight, allow_short,
risk_free, holdout_fraction, returns, covariance, current_weights}`) returns a job polled at
`/v1/research/jobs/<id>`; `GET /v1/research/frontier/catalog` lists the limits.

## 8. Stress it (Forecast, `FC`)

- **Projection**: Monte Carlo of a saved backtest's returns (block bootstrap, i.i.d. bootstrap, Student-t or GBM). Read the 5th-percentile path and the probability of breaching your drawdown limit, not the median.
- **Price forecast › Monte Carlo models**: pick a *Monte Carlo* entry in the Price forecast **Model**
  dropdown to simulate price paths for one instrument instead of a point forecast. Drift and volatility are estimated from
  daily log returns over a lookback (default three years): volatility as the historical or EWMA (λ 0.94)
  standard deviation; expected return as the historical mean (`μ = mean·252 + σ²/2`), the same shrunk toward
  zero by its t-statistic, the risk-free rate, or zero. The drift's standard error is `σ/√years`, so the
  page flags drifts that are not significant (most are). Models: **geometric Brownian motion** (the default,
  checked against its lognormal closed form), GBM with **Student-t** shocks (fat tails), **Merton jump
  diffusion** (jumps found beyond four robust standard deviations), **GARCH(1,1)** (volatility clusters
  and reverts from today's level) and a **block bootstrap** of real returns. Every model is calibrated to
  the same expected price, so they differ in risk shape. Output: a fan chart with sample paths, the
  probability of a gain and of reaching price targets, VaR/CVaR, drawdowns, a model comparison and
  **calibration at past origins** (re-estimated with only the data available then): if the 80% band held
  the realized price far less than 80% of the time, the model understates risk. Stale or lagging history
  is refetched before simulating.
- **Replay**: rerun the strategy through the COVID crash or the 2022 rate shock.
- **Shock**: apply beta-scaled market moves to the current portfolio.

## 9. Size it and monitor it

- **Sizing**: Kelly calculators (`POST /v1/risk/kelly`, `quanterm.risk.binary_kelly`). Use half-Kelly or less, because estimated edges are noisy.
- **Live signals**: on a finished backtest choose **Arm live**. The strategy is re-evaluated with the same engine after every completed session (the stream service checks every `QUANTERM_SIGNAL_EVERY` seconds; Celery beat does it when Redis is configured), and **Signals** (`SIG`) plus the Markets home show each session's target position and action (enter, exit, flip, hold). Signals are research output; nothing is sent to a broker.
- **Monitoring**: paper-trade with **Portfolio** live marks and compare live results against the backtest's distribution from step 8.

## Current limitations to design around

- Shorting is opt-in: enable **Allow short selling** (`allow_short`, optional `borrow_bps`) on the backtest, and let the strategy emit negative weights (pipeline `short_entry` / `short_exit`, or `allow_short = True` on an SDK class). No leverage: short value may not exceed equity.
- A backtest trades one instrument but may read others: cross-asset pipeline blocks (ratio, spread, beta, correlation, external), models with such features and SDK strategies with a `universe` fetch those instruments automatically. Each of their bars becomes visible only after its own market closes (a Tokyo close is visible to a New York decision the same day; a New York close reaches Tokyo the next session). FRED series are visible from their publication date (exact with `FRED_API_KEY`, estimated otherwise). Portfolio (multi-asset) backtests live on their own page (see 7b).
- Backtests default to total-return prices (dividends reinvested). Use `--adjustment raw` / **Prices › As traded** for real prices with share splits and cash dividends, or `split` for price-only returns.
- Backtests evaluate causal strategies in one pass (about 0.1 s per 1,500 bars); SDK strategies that override `fit()` still run bar by bar.
