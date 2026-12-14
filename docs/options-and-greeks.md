# Options data, implied metrics and greeks

The code lives in:
- `quanterm/options/` (`greeks.py`, `metrics.py`, `service.py`)
- `quanterm/feeds/options.py`
- `quanterm/portfolio/greeks.py`
- `quanterm/analytics/exposure.py`

## Option chains (Data › Options)

Chains come from Cboe's free, keyless delayed quotes, about 15 minutes behind. Each
contract has bid/ask, volume, open interest, implied volatility and greeks. OCC symbols
are parsed into expiry, call/put and strike, and indices use Cboe names (`^SPX` → `_SPX`).
The Yahoo source still exists, but it falls back to Cboe when Yahoo's session or rate
limit fails.

## Pricing and greeks

`bsm(spot, strike, years, vol, rate=, dividend=, right=)` gives the Black–Scholes–Merton
price and greeks in desk units:
- delta and gamma per $1
- vega per 1 volatility point
- theta per calendar day
- rho per 1% rate move

`implied_vol(...)` inverts a price by bisection on the volatility interval, so it stays
accurate for tiny out-of-the-money prices.

## Options-implied metrics (point in time)

From each chain snapshot, `chain_metrics` computes:

| Metric | Meaning |
|---|---|
| `atm_iv_30`, `atm_iv_90` | At-the-money implied volatility at 30 / 90 days (interpolated in total variance) |
| `term_slope` | 90-day minus 30-day ATM IV (negative = stress) |
| `skew_25d` | 25-delta put IV minus 25-delta call IV, about 30 days out |
| `put_call_volume`, `put_call_oi` | Put/call ratios on volume and open interest |
| `gamma_exposure` | Σ gamma × OI × 100 × S² × 1%, calls minus puts (dealer convention) |
| `delta_exposure` | Open-interest-weighted delta notional |
| `dealer_gamma_exposure` | `gamma_exposure` under an explicit, switchable sign convention (see below) |
| `dealer_gamma_norm` | Dealer gamma ÷ gross gamma, in −1..1 — the net gamma tilt, comparable across names and time |
| `gamma_flip` | Spot level where net dealer gamma crosses zero (the long-/short-gamma boundary) |
| `spot_vs_flip` | `(S − gamma_flip) / S`; positive = above the flip, in the long-gamma regime |
| `realized_vol_20`, `iv_rv_spread` | 20-session realized volatility and ATM IV 30 minus it |

Live check: the computed `atm_iv_30` matches Cboe's published IV30 (SPX 14.22% vs 14.23%).

**History.** Free option data is a snapshot only, so `OptionsMetricsService` builds the
history itself:
- It captures each tracked symbol once per session after the New York close. Tracked symbols are those captured before, on the watchlist, or used by armed strategies.
- Capture runs from the stream service's loop, or from the `capture_options` Celery beat task.
- A value counts from its capture time, the same rule as fundamentals counting from their filing date.
- History starts when capture starts. For decades of market-wide implied volatility, use `^VIX`, `^VIX9D`, `^VIX3M` and `^VVIX` from the price feed (for example with an `external` or `ratio` block).

**Where it appears:**
- **Rules builder:** the Options metric block, in the Company data group.
- **SDK:** `self.ctx.options(symbol, index)`.
- **API:** `GET /v1/options/<symbol>/metrics` returns the latest values plus the capture history.
- **Options page:** KPI tiles and a history table.

## Dealer positioning and the gamma regime

`gamma_exposure` (`calls +, puts −`, scaled by OI, the multiplier and S²) is the standard
SpotGamma/SqueezeMetrics **dealer** gamma exposure. The dealer-positioning metrics make its
sign convention explicit and add a regime read:

- **Convention.** `chain_metrics(..., convention=...)` selects the per-right sign. The default
  `long_calls_short_puts` matches `gamma_exposure`; `short_calls_long_puts` is its mirror. Under
  the default, **positive `dealer_gamma_exposure` means dealers are net long gamma**: their
  hedging sells rallies and buys dips, so moves are *dampened* (mean-reverting, "calm").
  **Negative means dealers are net short gamma**: hedging buys rallies and sells dips, so moves
  are *amplified* — the "market-maker momentum"/squeeze regime.
- **`gamma_flip`.** Net dealer gamma is recomputed with Black–Scholes across a grid of
  hypothetical spot levels (±15%, 41 steps by default) and the zero-crossing nearest spot is the
  flip. Above it the book is long gamma; below it, short gamma. `spot_vs_flip` normalizes the
  distance. A perfectly balanced book has no flip (`None`).
- **`dealer_gamma_norm`.** Raw dollar GEX is not comparable across names; dividing by gross gamma
  gives a bounded tilt (−1..1) suitable for ranking or z-scoring.

### Gamma-regime mean reversion (avoiding market-maker momentum)

These metrics drive a rules-builder (`pipeline`) strategy that fades pullbacks **only** when
dealers are long gamma, and stands aside in the short-gamma momentum regime:

```json
{"blocks": [
  {"id": "gex",     "op": "options_metric", "params": {"metric": "dealer_gamma_norm"}},
  {"id": "flip",    "op": "options_metric", "params": {"metric": "spot_vs_flip"}},
  {"id": "calm",    "op": "gt", "input": "gex",  "params": {"value": 0.0}},
  {"id": "above",   "op": "gt", "input": "flip", "params": {"value": 0.0}},
  {"id": "regime",  "op": "all", "params": {"inputs": ["calm", "above"]}},
  {"id": "z",       "op": "zscore", "input": "close", "params": {"window": 20}},
  {"id": "dip",     "op": "lt", "input": "z", "params": {"value": -1.0}},
  {"id": "entry",   "op": "all", "params": {"inputs": ["regime", "dip"]}},
  {"id": "rebound", "op": "gt", "input": "z", "params": {"value": 0.0}}
],
 "signal": {"entry": "entry", "exit": "rebound", "mode": "event"}}
```

Because option history only starts when capture starts, backtest samples are short — validate
the mechanism on liquid underlyings (`_SPX`, `QQQ`) and run it forward on paper in parallel.

## Portfolio greeks (Portfolio › Greeks)

The paper-portfolio summary attaches dollar greeks to every position:
- **Stocks, ETFs and crypto:** delta only, equal to the position's market value.
- **Options:** Black–Scholes with the volatility implied by the position's own mark and the underlying's latest quote (from a stock held in any book, or the market stream), at a 4% rate. Expired options use intrinsic delta.
- **Totals:** dollar delta, gamma per 1% move, vega per volatility point and theta per day, overall and netted by underlying. A covered call, for example, shows less delta than its shares alone.
- **Missing inputs:** a position without a mark or an underlying quote shows the reason in its status.

## Strategy exposure (backtests)

For stock strategies, delta is the position itself. Backtest and portfolio-backtest
reports include an `exposure` block, shown as KPI tiles:
- net and gross exposure over time
- current dollar delta (by name, for portfolios)
- beta to the traded instrument or benchmark, and beta-adjusted delta
- share of time long and short
