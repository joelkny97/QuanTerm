# News and social feeds

The code lives in `quanterm/news/` (`sources.py`, `parser.py`, `service.py`), with API
routes in `services/api/news.py`.

## Sources

| Source | Kind | Access |
|---|---|---|
| Google News (search RSS) | news | free |
| Nasdaq (symbol RSS) | news | free |
| Seeking Alpha (symbol RSS) | news | free |
| Reddit: r/stocks, r/wallstreetbets, r/options, r/investing (search RSS) | social | free (the JSON API is blocked; RSS works) |
| StockTwits (symbol stream) | social | free; posters' own bullish/bearish labels are used |
| Unusual Whales headlines and option-flow alerts | news / flow | `UW_API_TOKEN` (paid); `GET /api/news/headlines?ticker=`, `GET /api/option-trades/flow-alerts?ticker_symbol=` |

Market-wide headlines for the Markets home come from CNBC (top stories and markets),
MarketWatch, Nasdaq markets, Seeking Alpha market currents and Google News Business.
Yahoo's RSS is rate-limited from some networks and is not used.

Unusual Whales also runs an official MCP server for AI tools
(`https://unusualwhales.com/public-api/mcp`, same Bearer token). You can add it to Claude
Code with `claude mcp add` once you have a key. QuanTerm itself calls the REST API.

## Parsing (rules, not a language model)

Each item gets:
- **Tickers.** Cashtags (`$AAPL`), known symbols, and company names written as proper nouns. Names come from SEC's list for the stock being looked up, the watchlist and the ~300 largest companies. Generic first words need the full name ("home depot", not "home").
- **Sentiment** in [-1, 1] from a finance word list, with negation handled ("not weak" is positive). StockTwits labels take precedence.
- **Direction:** bullish, bearish or neutral.
- **Price action:** moves ("jumps 4.5%" → ▲4.5%), option strikes ("335 puts"), levels ("breaks out above $200").
- **Events:** earnings, analyst, merger, legal, product, capital, regulatory, management, options flow.
- **Industries:** semiconductors, AI, banks, energy, autos/EV, biotech/pharma, retail, software/cloud, crypto, rates/macro.

## History and point-in-time metrics

Feeds only show recent items, so every fetch is stored. Items are deduplicated by id and
by normalized headline, since syndicated stories appear in several feeds. Each item's
ticker mentions are stored too.

Tracked symbols (fetched before, or on the watchlist) refresh hourly through the stream
service loop or the `capture_news` Celery beat task, so history keeps growing.

Session metrics count items published since the previous session close:
- `mentions`, `news_count`, `social_count`
- `sentiment`, `bullish_share`
- `buzz`: mentions over their 20-session average

Use them through the **News & social metric** block (Company data group) or
`self.ctx.news(symbol, index)`. A story published after the close counts toward the next
session.

## UI and API

- **Data › News & social** (`NEWS AAPL`):
  - KPI tiles: mentions, sentiment, bullish/bearish share, co-mentioned tickers
  - mentions per day
  - events and industries
  - price levels and strikes traders mention
  - the feed, filterable by news or social, with links, chips and sentiment
- **Markets home › Top news:** latest market headlines with links, plus trending tickers that link to their feeds.
- **API:**
  - `GET /v1/news/<symbol>?days=&kinds=&refresh=1`
  - `GET /v1/news/market`
  - `GET /v1/news/catalog`
  - `GET /v1/news/<symbol>/flow` (Unusual Whales)

Co-mentions (tickers in the same item) feed the relationship graph's `CO_MENTIONED` links
(see docs/relationship-graph.md).
