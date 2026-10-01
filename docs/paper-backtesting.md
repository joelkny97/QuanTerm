# Pair research and paper order replay

Open **Portfolio book**, create a book and add instruments. Fetch and save daily OHLCV in **Historical data**, using the same date range for every instrument. In **Paper trading backtest**, select datasets and a mode, then run. Completed reports persist in SQLite, including source book, input bars, configuration/hash, signals, orders, fills, equity and drawdown. Download the report as JSON or reopen it in the saved-report selector.

- **Pending-order replay** starts with the book's current cash/holdings, marked at the first historical open, and treats all pending orders as placed before that open. It is a what-if scenario, not a reconstruction of actual order submission times. Previous filled/cancelled orders are excluded. Market orders fill at the open with slippage. Marketable limits get an open fill capped by their limit; other touched limits fill at the limit using a close-time proxy. Open fills precede touches; within each phase, stored order sequence applies. Insufficient cash/holdings rejects an order without retry. Untouched orders remain pending.
- **Pair log-ratio mean reversion** standardizes log(A/B) against its prior rolling mean and sample standard deviation. It enters long the relatively cheap leg and short the expensive leg with equal dollar weights.
- **Pair OLS spread mean reversion** fits A = alpha + beta B on prior observations, then standardizes the current residual against prior residuals. Its hedge uses beta shares of B per share of A, approximated with integer shares. Nonpositive beta or a degenerate window flattens the pair.

Pairs start flat with configured capital, independently of existing positions/orders. Default lookback is 20 bars; entry/exit/stop z-scores are 2/0.5/4. Mean crossing or proximity exits; exceeding the stop flattens rather than entering. Weights freeze until exit, both legs execute at the next shared open, and tiny allocations that cannot buy both legs remain flat. Commission/slippage are basis points. Gross entry exposure is capped by the configured fraction of NAV (maximum 1). A later open with gross exposure exceeding NAV triggers synthetic liquidation. Calendar-day borrow charges apply to prior-close short notional. Positions remain marked at sample end, with no forced final liquidation.

These are transparent research baselines informed by Ernest Chan's discussion of mean reversion, hedge estimation and backtesting pitfalls, not exact reproductions of a book strategy. See Chan's [Pair Trading Stocks](https://www.epchan.com/subscription/PairTradingStks.pdf) and [Backtesting and its Pitfalls](https://epchan.com/img/links/Backtesting-and-its-Pitfalls.pdf). Rolling regression alone is not a cointegration test. Pair selection, stationarity tests, walk-forward validation and multiple-testing controls remain separate research tasks.

## Data and execution limits

Each active instrument needs 1–2,000 daily bars with identical sessions; no forward filling or silent date intersection. Up to 12 instruments per order replay; pair modes use two stocks/ETFs. Raw-price corporate actions and changing adjustment factors are rejected. Option replay needs actual contract-symbol bars, uses the contract multiplier and cannot cross expiry. No exercise or settlement model exists. The adapter assumes New York daily session hours unless rows supply explicit open/close timestamps; it does not supply an exchange calendar.

This is an order-record replay, not a bid/ask-depth simulator. There is no liquidity, queue, partial-fill, cash-interest or real brokerage margin model. Shorts assume borrow availability. A close-confirmed spread stop cannot protect against the next opening gap. Backtests never modify the working paper book or route broker orders.

## CLI and API

The core depends on Python research packages, not Flask or React:

```sh
.venv/bin/python -m quanterm.cli.paper_backtest --book portfolio.json --data bars.json --config pair.json --output report.json
```

`bars.json` maps instrument IDs from the exported book to arrays of OHLCV rows. `pair.json` accepts `PaperConfig` fields, for example:

```json
{"strategy":"pair_ols","leg_a":"INSTRUMENT_A_ID","leg_b":"INSTRUMENT_B_ID","lookback":20,"entry":2,"exit":0.5,"stop":4,"initial_cash":10000,"gross_weight":0.5,"commission_bps":5,"slippage_bps":5,"annual_borrow_rate":0.03}
```

Omit `--config` for pending-order replay. UI execution uses `POST /v1/portfolio-books/<id>/backtests` with `{ "datasets": { "instrument-id": "saved-dataset-id" }, "config": { ... } }`. Poll `GET /v1/paper-jobs/<job-id>`, fetch `GET /v1/paper-runs/<job-id>`, or list `GET /v1/portfolio-books/<id>/backtests`. Two workers and eight in-flight jobs bound local execution. Pending jobs are process-local; completed reports survive restart. Use a single API process for this local queue.
