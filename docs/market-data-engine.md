# Market data engine: history, splits, dividends and quality

How daily price data is fetched, stored, checked and adjusted. Code lives in
`quanterm/feeds/{history,adjustments,quality}.py`.

## Fetching

`HistoryService.fetch(symbol, start, end)` serves daily history of any length a
provider holds (stocks, ETFs, indices, FX, futures and crypto via Yahoo symbols).

- **Chunked.** Ranges are split to fit provider limits: 2,700 days per request, or 1,800 for 24/7 crypto, which stays under the 2,000-bar cap.
- **Cached.** Completed bars are stored in `artifacts/history_cache.sqlite3`. Set `QUANTERM_HISTORY_CACHE` to another path, or to `off` to disable the cache. A repeat request fetches only missing history plus the last 7 days, which providers may revise.
- **Self-healing.** When a refresh brings a split or dividend the cache hasn't seen, the whole cached range is refetched. Back-adjusted history changes retroactively, so old and new bases are never mixed.
- **Offline fallback.** If the provider fails, cached bars are served with `stale: true`.
- **Listing date.** History that starts after the requested date is trimmed and remembered.

The research lab, ML lab, forecasts and `POST /v1/data/history` (daily Yahoo
sources) all use this service.

## Price bases

Providers disagree on what `close` means:

| Provider | `close` | Dividend amounts |
|---|---|---|
| Yahoo | split-adjusted | split-adjusted |
| Alpha Vantage `TIME_SERIES_DAILY_ADJUSTED` | as traded | as paid |
| Your files | either | either |

Datasets keep provider prices plus `dividend` / `split_ratio` fields. The basis
comes from the provider, or, for files, from the price jump at each split.
`adjust(rows, mode)` then derives every adjustment from the actions themselves:

| Mode | Prices | Use it for |
|---|---|---|
| `total_return` (default) | splits and dividends back-adjusted (`1 − D/C₍t−1₎` per dividend) | research, signals, performance including dividends |
| `split` | split-adjusted only | price-return studies |
| `raw` | as traded | realistic execution: the backtest splits shares and pays dividends in cash |

In `raw` backtests the strategy still sees total-return prices, so its
indicators never jump at a split. Fills, marks and the book use real prices.

**Reconciliation.** The computed factors are compared with the provider's
`adjusted_close`. Against Yahoo, AAPL 1995–2025 (4 splits, 54 dividends) agrees
to within 10⁻⁶. A larger gap means the provider's events and adjusted close
disagree; KO's 2001 dividend is an example. When a file has `adjusted_close` but
no dividend events, the dividends are recovered from the factor steps.

Actions dated on a closed day, such as 2001-09-12, apply at the next session.

## Quality checks

Every fetched or imported dataset gets a `quality` report (`assess`). It fails on
errors and lists warnings for review:

- **Errors:**
  - missing or non-positive prices
  - an OHLC range violation larger than 0.5%
  - an impossible action, such as a dividend at least as large as the prior close
- **Warnings:**
  - duplicates
  - gaps longer than 5 days
  - zero volume
  - stale prices (5 or more unchanged closes)
  - jumps above 35%
  - a possible unrecorded split (a move of about a common split ratio with no split on record)
  - an adjusted-close mismatch

**Cleaning.** Rows without prices are dropped. High/low ranges that miss open or
close by 0.5% or less are widened, which covers Yahoo FX snapshot timing. Both are
reported, and no price is ever invented.

## Interfaces

- **CLI:** `quanterm-data fetch | actions | check | adjust | cache` (see `--help`). Without an install, run `.venv/bin/python -m quanterm.cli.data`.
- **Backtest CLI:** `quanterm-backtest --adjustment total_return|split|raw`.
- **API:**
  - `POST /v1/data/history` (adds `quality`, `corporate_actions`, `cached`, `stale`; `refresh: true` bypasses the cache)
  - `POST /v1/data/actions`
  - `GET` and `DELETE /v1/data/cache`
  - `GET /v1/datasets/<id>/export/<format>?adjustment=…`
  - `POST /v1/backtests` with `dataset_id` instead of inline `rows` (up to 15,000 bars)
- **UI:** Data › Historical shows quality and corporate actions and can export adjusted prices. The Backtest page has a **Prices** setting and runs long fetched histories from the saved dataset.
