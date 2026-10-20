# Company fundamentals and corporate events

Two feeds sit beside the price feed. Code lives in `quanterm/fundamentals/` and
`quanterm/events/`, and the API routes are in `services/api/fundamentals.py`.

## Setup

US company data comes from SEC EDGAR. EDGAR is free and needs no key, but it
requires a declared contact on every request:

```bash
export QUANTERM_SEC_USER_AGENT="Your Name you@example.com"   # on the API server / CLI shell
export ALPHAVANTAGE_API_KEY=...                              # optional: EPS estimates and surprises
```

Responses are cached in the history cache file (`QUANTERM_HISTORY_CACHE`):
filings for 6 hours, facts for 12 hours and the ticker map for 7 days. If EDGAR
is unreachable, a stale cached copy is served.

## Fundamentals

| Source | Coverage | Filing dates | Restatements |
|---|---|---|---|
| SEC EDGAR XBRL (default for US filers, including IFRS 20-F filers such as SAP, ASML and Toyota) | full XBRL history (about 2009 onward) | exact | every version kept |
| Yahoo timeseries (fallback for non-SEC listings such as `7203.T`) | about 5 quarters and 4 years | estimated: period end + 45 days (quarters) or 75 days (years) | latest only |

**Metrics.**

| Group | Metrics |
|---|---|
| Income statement | revenue, gross_profit, operating_income, net_income, research_development |
| Per share | eps_diluted, eps_basic, dividends_per_share |
| Cash flow | operating_cash_flow, capex |
| Balance sheet | total_assets, current_assets, total_liabilities, current_liabilities, long_term_debt, cash, equity |
| Shares | shares_outstanding, diluted_shares |

Each metric maps to a priority list of US-GAAP and IFRS tags (`facts.METRICS`).
Fiscal Q4 flows are derived as fiscal year minus the nine-month year-to-date and
marked `derived`.

**Point-in-time rules** (`facts.point_in_time`):
- A value filed on day D is usable from D+1. A restatement replaces the earlier figure only from its own filing date.
- `ttm` sums the four latest consecutive quarters. Once a 10-K is the newest filing, the fiscal year is used instead.
- Per-share values and share counts are rescaled for splits that happen after their filing date. Valuation ratios therefore use as-traded prices consistently and never jump at a split. Unadjusted, AAPL's P/E would have read 4× too high from 2020-09-01 until the next 10-Q.

**Daily series** (`FundamentalsService.daily`) give each session `<flow>_ttm` and
`<stock>` columns plus these ratios:
- valuation: `market_cap`, `pe_ttm`, `ps_ttm`, `pb`
- yields: `earnings_yield`, `fcf_yield`
- margins: `gross_margin`, `operating_margin`, `net_margin`
- returns and leverage: `roe`, `debt_to_equity`
- growth: `revenue_growth_yoy`, `eps_growth_yoy`

Ratios are skipped when the financials' currency differs from the listing's,
for example SAP files in EUR while its NYSE listing trades in USD.

## Corporate events

`EventsService.events(symbol, start, end, types=None)` merges three sources:

- **8-K items.** Earnings release (2.02), M&A (2.01), material agreements (1.01/1.02), management changes (5.02), restatement / non-reliance (4.02), restructuring (2.05), impairment (2.06), bankruptcy (1.03), auditor change (4.01), shareholder votes (5.07), Reg FD (7.01), other (8.01) and more.
- **Filings.** 10-Q, 10-K, 20-F, 6-K, proxies, offerings, 13D/13G and Form 25. Form 4 insider trades are returned only when asked for.
- **The price feed.** Dividends as paid and splits.

Each event carries:
- `timestamp`: the SEC acceptance time
- `timing`: before_open, market_hours or after_close (New York)
- `session`: the first session whose close can reflect the event
- `url`: a link to the filing

Earnings events also carry the reported quarter, EPS and revenue from the filings.
With `ALPHAVANTAGE_API_KEY` set, they also carry the estimate and surprise.

**Caveat.** A company's press release can precede the SEC acceptance by a few
hours. For after-close releases, both land on the same reaction session.

**Event studies.** `event_study(close, sessions, benchmark=…, window=(-5, 20))`
returns mean and median cumulative (abnormal) returns, anchored at the close
before the event. It also reports the reaction-day mean, typical size, t-stat,
post-event drift and the share of events positive by the end of the window.

## Using them

- **UI.** Data › Fundamentals (`FA AAPL`) and Data › Events (`EVT AAPL`), which includes an earnings reaction study.
- **CLI.**
  - `quanterm-data fundamentals AAPL [--period FY]`
  - `quanterm-data fundamentals AAPL --daily --start 2015-01-01 --out f.csv`
  - `quanterm-data events AAPL --types earnings`
- **API.**
  - `GET /v1/fundamentals/<sym>?period=Q|FY`
  - `GET /v1/fundamentals/<sym>/daily?start=&end=&columns=`
  - `GET /v1/events/<sym>?start=&end=&types=`
  - `POST /v1/events/study`
  - `GET /v1/fundamentals/catalog`
- **Strategy SDK.**
  - `self.ctx.fundamentals(panel.primary, panel.index)` returns a point-in-time DataFrame.
  - `self.ctx.events(panel.primary, panel.index, types=("earnings",))` returns the events.
  - Both are memoized, so calling them on every bar is cheap. `quanterm-sdk check` swaps in deterministic synthetic versions, so contract checks stay offline.
  - Example: `user_strategies/earnings_drift.py`.

- **Rules builder blocks** (Company data group): **Fundamental** (any point-in-time metric
  or ratio, e.g. `pe_ttm`, `revenue_growth_yoy`), **Sessions since event** and **Within N
  sessions of event** (earnings, dividends, splits, management changes, M&A, restatements,
  filings). They read the instrument being evaluated and load automatically in the research
  lab, ML training, backtests and live signals, with the same point-in-time rules.
- **Cross-sectional screens:** portfolio backtests (`PBT`) with an SDK `PortfolioStrategy`
  can rank a universe on fundamentals (see `user_strategies/value_momentum.py`).

Not yet covered: analyst estimates without Alpha Vantage.
