# Data sources

**Settings → Data sources** (`/settings#data-sources`) is the only place market-data providers are set up. Every data page
(Market data, Watchlist, Live ticks, Option capture) builds its source picker from it and starts on the configured default.
The picker's **Manage sources** link opens the settings section. Provider status no longer appears in the footer.

## Providers

| Provider | Gives | Credential (env fallback) |
|---|---|---|
| Yahoo Finance | history (intraday + daily, adjusted), quotes, option chains, live ticks | none |
| Alpha Vantage | history (intraday + daily, adjusted), quotes, events | `ALPHAVANTAGE_API_KEY` |
| Polygon.io | daily history, quotes | `POLYGON_API_KEY` |
| Tiingo | daily history (adjusted), quotes | `TIINGO_API_KEY` |
| Twelve Data | daily history, quotes (FX `EURUSD=X` → `EUR/USD`, crypto `BTC-USD` → `BTC/USD`) | `TWELVE_DATA_API_KEY` |
| Finnhub | quotes | `FINNHUB_API_KEY` |
| EODHD | daily history (adjusted), quotes (`AAPL` → `AAPL.US`) | `EODHD_API_KEY` |
| Cboe | delayed option chains | none |
| FRED | macro series | `FRED_API_KEY` (optional; keyless CSV otherwise) |
| SEC EDGAR | fundamentals, filings, universe | `QUANTERM_SEC_USER_AGENT` ("Your Name you@example.com"; not secret) |
| Unusual Whales | news and flow | `UW_API_TOKEN` |
| Crypto exchanges | crypto history through `ccxt` | none (package must be installed) |

The catalog lives in [quanterm/datasources/catalog.py](../quanterm/datasources/catalog.py). A provider row declares its
credential and capabilities. A source row (`yahoo_daily`, `tiingo_daily`, `finnhub_quotes`, …) declares its kind
(`history`, `quotes`, `options` or `stream`), its intervals and whether it returns adjusted closes.

## How settings resolve

- **Keys:** `credential(env)` returns the key saved in Settings first, then the environment variable. Saved keys are
  encrypted with the Fernet secret in `quanterm/core/secrets.py`. They are never returned to the browser: the API sends
  only whether a key is set, where it came from and its last four characters.
- **On/off:** a provider that is turned off is refused by every source that uses it, with a message pointing to Settings.
- **Defaults:** `default_source(kind)` returns the saved default per kind. Without one it falls back to `yahoo_daily`,
  `yahoo_quotes`, `cboe_options` and `yahoo_stream`. A source can only become the default once it is configured.
- **Caching:** settings are cached for 10 seconds per database. Quotes are cached for 30 s (Yahoo), 5 min (Alpha Vantage)
  or 1 min (others). Price history goes through the local history cache.
- **Backtests:** daily history without adjusted closes (Polygon, Twelve Data) is flagged `backtest_ready: false`.
- **Live mode:** live history is Yahoo-only.

## API

| Route | Who | What |
|---|---|---|
| `GET /v1/data-sources` | any signed-in user | providers with status (`ready`, `needs_key`, `optional`, `off`), sources, defaults, `can_manage` |
| `PATCH /v1/data-sources/<provider>` | `sources.manage` (admin) | `{enabled}`, `{credential}` or `{clear: true}` |
| `PUT /v1/data-sources/defaults` | `sources.manage` | `{kind: source}` pairs |
| `POST /v1/data-sources/<provider>/test` | `sources.manage` | a small live request (AAPL bars, quote, chain or series) with timing |
| `GET /v1/sources` | any signed-in user | the source list used by pickers, with defaults |

## Adding a connector

1. Add a class with `fetch_ohlcv(...)` and/or `fetch_quote(...)` to
   [quanterm/datasources/connectors.py](../quanterm/datasources/connectors.py), returning the standard row shape. Register it
   in `CONNECTORS`.
2. Add the `Provider` and its `Source` rows to the catalog.
3. Add a parsing test with a fake `urlopen` to [tests/test_data_sources.py](../tests/test_data_sources.py).

The settings page, pickers and the connection test pick up the new provider automatically.

`configs/api_sources.yaml` and `QUANTERM_SOURCES_CONFIG` were removed. The catalog replaces them.
