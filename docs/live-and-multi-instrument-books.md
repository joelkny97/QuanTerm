# Live ticks and multi-instrument portfolio books

Start Flask and Next.js using the existing setup instructions. Open **Tick stream** (`/data/stream`) or **Portfolio book** (`/portfolio`). The core modules remain independent of React and Flask.

## Live desk

Daily live-data polling now lives on the homepage under **Live data**, alongside **Strategy research**. Its completed-bar handoff updates the home backtest form directly. The previous `/data/live` address redirects to `/#live-data`.

Tick-stream charts use full-width panels, capped candle widths, intraday 5m/15m/1h/All range controls, drag-to-zoom, Shift-drag panning, and a navigator. The minimum time span is five minutes; empty time remains visible without fabricating bars.

The page starts live mode with AMZN, AAPL and MSFT. Select up to six symbol/source pairs, including Yahoo websocket subscriptions and configured Yahoo/Alpha Vantage quote sources. Toggle **Live ticks** off to stop the session while retaining displayed prices and candles. On resumes a fresh session. Adding/removing feeds or changing the 15-second, 1-minute or 5-minute candle interval also starts a fresh session.

The Python service holds upstream websocket subscriptions open and reconnects after errors with bounded backoff. The browser polls snapshots every two seconds without overlapping requests. Quote fallbacks refresh every 30 seconds, subject to the existing provider cache (30 seconds Yahoo, 300 seconds Alpha Vantage). Provider timestamps and stale/error labels remain visible; snapshots are not a guarantee of real-time entitlements.

`TickCandles` in `quanterm/feeds/live.py` aggregates received prices into OHLC. Exact timestamp/price duplicates and late events are ignored. The current candle is forming; gaps are not filled. Separate panes show provider historical traded volume and received live-update counts. Missing volume/counts remain null; the tick decoder does not provide reliable per-trade volume. Quote-only sources produce sampled-price candles rather than a complete tick history. The initial fallback quote does not become an invented websocket candle.

Sessions keep 180 recent live bars plus up to 3,000 saved/historical bars per feed, four active sessions per API process, and expire after 30 seconds without a browser heartbeat. Stop/unmount releases upstream sockets. Received candles are checkpointed every 15 seconds and on stop to the compressed `live_chart_history` table; API restarts restore saved chart history. A crash may lose the latest uncheckpointed ticks. An already-running HTTP quote fetch may finish after stop but cannot update the stopped session. This is a local single-process deployment, not a distributed market-data service. Existing bounded capture/export remains available at POST `/v1/data/stream` and through the CLI.

Endpoints: POST `/v1/live-sessions` with `{ "subscriptions": [{ "symbol": "AMZN", "source": "yahoo_stream" }], "interval": 60, "lookback": 86400 }`; GET `/v1/live-sessions/<id>` for snapshots/heartbeat; POST `/v1/live-sessions/<id>/stop`.

## Historical warm-up

Select **History window**: past hour (`3600`), past 24 hours (`86400`, default), or past five days (`432000`). These are elapsed calendar windows, not trading-session counts. Empty windows during market closures remain empty unless saved data falls within the range. The range buttons/navigator zoom the data already loaded; the history-window selector determines the server fetch span.

The core loader (`quanterm/feeds/chart_history.py`) first reads matching saved intraday datasets and the live-candle cache, then refreshes from the configured historical provider. Yahoo stream/quote feeds use `yahoo_daily`; Alpha quotes use `alpha_history`. A source can override this mapping with `history_source` in its server configuration. Source, symbol and candle interval must match; daily bars are never used as intraday candles. Successful provider fetches are cached for five minutes. Missing credentials, empty responses and provider outages keep saved candles available with a visible message while live ticks continue.

One-minute and five-minute modes request matching provider intervals. Fifteen-second mode uses recorded candles only; no one-minute candle is expanded into fictional sub-minute prices. Completed provider bars take precedence over partial observed bars at the same timestamp. Forming provider bars are excluded from the warm-up. Live OHLC uses earliest open/latest close and high/low extrema. Repeated checkpoints do not duplicate bars or add their counts again; counts become unknown when captures overlap across separate sessions.

History loads in the background (two provider warm-ups at a time per session), independently of quotes and live subscriptions. Up to 3,000 recent bars per source/symbol/interval and five calendar days are retained in the local cache. Longer or denser requests can therefore be truncated to the most recent bars. Changing feed, interval or history window starts a new subscription with matching saved/provider history.

## Portfolio book

Create a named USD paper portfolio with initial cash, then add stocks, ETFs, crypto and distinct option contracts. Options require underlying, call/put, expiry, strike and a contract multiplier (default 100). They remain distinct even if display symbols overlap. Crypto accepts fractional quantities; shares and contracts must be whole numbers.

Add market/limit paper orders for any instrument. Orders remain pending until a user records a full fill or cancels them. Fills atomically update cash, average cost, holdings, fees, realized P&L and the ledger. Limit prices, available cash and holdings are enforced at fill time. Pending orders do not reserve balances. Record a manual mark to update valuation or export the full portfolio as JSON.

These books do not route real trades and are separate from historical single-symbol backtest books. They model fully funded long positions, with no margin, FX conversion, exercise/expiry processing, corporate actions, partial fills or automated market execution. Marks are manually supplied or last-fill prices; equity is not a live brokerage balance. Buy fees are expensed immediately into realized P&L; average cost excludes fees. The order book is an order ledger, not exchange market depth.

Core accounting: `quanterm/portfolio/multi.py`. Atomic compressed SQLite persistence: `quanterm/storage/multi.py`, table `multi_books` in the existing research database. Mutations use `BEGIN IMMEDIATE` to prevent concurrent fills from overspending. Books support up to 100 instruments and 2,000 orders; the listing returns the latest 200 books.

Endpoints: GET/POST `/v1/portfolio-books`, GET `/v1/portfolio-books/<id>`, POST `/v1/portfolio-books/<id>/{instruments,orders,fills,cancel,marks}`. JSON fields match the page forms and core action contracts. New portfolios and all mutations persist across API restarts.
