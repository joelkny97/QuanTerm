# Bulk data downloads

Every data page (Historical, Live daily, Fundamentals, Events, News & social, Options) can pull its feed for many symbols at once and return a single CSV or a ZIP with one CSV per symbol. There is no separate tab: it is the **Bulk download** button in the page's symbol field.

## Feeds

| Feed | What one row is | Options | Max symbols |
|---|---|---|---|
| `history` | a daily OHLCV bar (with dividends and splits) | start, end (default: the last year) | 600 |
| `quotes` | the latest quote | none | 600 |
| `fundamentals` | one statement line item for one period (SEC XBRL) | period `Q` or `FY`, limit (periods per symbol) | 600 |
| `events` | an earnings date, filing, split or dividend | start, end (default: the last two years) | 600 |
| `options_metrics` | the latest IV, skew, term structure, put/call and gamma snapshot | none | 600 |
| `options_chain` | one listed contract (Cboe, delayed) | expirations `nearest` or `all` | 100 |
| `news` | a headline or social post that mentions the symbol | days | 600 |

## Choosing symbols

- **Type or paste.** Separate tickers with commas, spaces, semicolons or new lines. Anything that isn't a ticker is skipped and listed.
- **Indices, sectors and industries.** Members are the latest holdings of a fund that tracks the index, read from that fund's SEC N-PORT report and matched to listed tickers by issuer name. Examples: the S&P 500 via VOO, the Nasdaq-100 via QQQ, the Russell 2000 via IWM, the 11 Select Sector SPDRs, and SMH, XBI, KRE and other industry funds. N-PORT is quarterly with a 60-day lag, so each list states its as-of date. Holdings that don't match a listed ticker are left out and counted. Cached for a day.
- **SEC industries (SIC).** Search SEC's SIC code list. A code's list is every company EDGAR files under that code that trades on NYSE or Nasdaq. Cached for a week.
- **Your watchlist.**

Lists can be combined, and single symbols can be added to or removed from the selection.

## The symbol field

- **Chips:** typed symbols stay as chips, saved in this browser and shared by all data pages. Click a chip to load it on the page, and × to remove it.
- **Bulk download:** stays disabled until two or more chips are ticked (or **Select all** is ticked). It opens a dialog on the same page with:
  - the page's feed and its options (Options also offers options metrics; Live daily also offers daily prices);
  - the ticked symbols, which can be edited or replaced with an index, sector, industry, SEC industry or the watchlist;
  - progress, failures, and the CSV and ZIP downloads;
  - that page's recent bulk downloads.

## How it runs

Jobs run in the API process, a few symbols at a time, depending on the feed's rate limits. A symbol that fails is recorded with its reason, and the rest continue. The finished status is one of:
- `succeeded`: every symbol returned data;
- `partial`: some symbols failed;
- `failed`: no symbol returned data;
- `cancelled`.

Results are stored in `QUANTERM_BULK_DIR` (default `artifacts/bulk`). The newest 25 jobs are kept, and finished jobs survive a restart. A job that was running when the API stopped shows as failed.

## API

| Method | Route | |
|---|---|---|
| GET | `/v1/data/baskets` | list catalog |
| GET | `/v1/data/baskets/<key>` | members of `sp500`, `tech`, `semiconductors`, `watchlist`, `sic:3674`… |
| GET | `/v1/data/baskets/sic?q=` | search SIC codes |
| GET | `/v1/data/bulk/feeds` | feeds, their options and limits |
| POST | `/v1/data/bulk` | `{feed, symbols, params, basket?}` → 202 with the job |
| GET | `/v1/data/bulk`, `/v1/data/bulk/<id>` | recent jobs; one job with per-symbol results |
| POST | `/v1/data/bulk/<id>/cancel` | stop after the symbols in flight |
| GET | `/v1/data/bulk/<id>/download?format=csv\|zip` | combined CSV, or a ZIP of per-symbol CSVs plus `manifest.json` |
