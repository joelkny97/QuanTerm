# Personal balance sheet

The balance sheet is under **Portfolio › Balance sheet** (command `NW`). It stores what you
own and what you owe, and computes net worth, liquidity and debt ratios and a daily net-worth
history.

The code:
- `quanterm/portfolio/balance_sheet.py`: the model and valuation
- `quanterm/storage/balance.py`: storage
- `services/api/balance.py`: the API

Data lives only in this QuanTerm database (SQLite `artifacts/quanterm.sqlite3`, or Postgres
with `DATABASE_URL`) and is never sent anywhere.

## Items

A sheet has a name, a currency (USD, EUR, GBP, CAD, AUD, JPY, CHF, INR, SGD, HKD), and optional
monthly take-home income and monthly expenses. Items use the sheet's currency.

| Assets | Liquid by default | Liabilities | Short-term by default |
|---|---|---|---|
| Cash & equivalents | yes | Mortgage | no |
| Taxable investments | yes | Auto loan | no |
| Retirement accounts | no | Student loan | no |
| Crypto | yes | Credit card | yes |
| Real estate | no | Personal loan | yes |
| Vehicles | no | Home equity line | no |
| Business interests | no | Taxes due | yes |
| Money owed to you | no | Other liabilities | yes |
| Other assets | no | | |

An item's liquid (or short-term) flag can be overridden.

Assets are valued one of three ways:
- **Manual:** the value you enter.
- **Holding:** a quantity of a stock, ETF or crypto symbol, valued at the newest stored market
  quote (`quotes` table, the same source as the paper books' marks). With a cost basis it shows
  the unrealized gain. With no quote, it uses the fallback value you entered and the page says so.
- **Paper book:** the equity of one of your paper books, marked to market.

Liabilities are balances with an optional APR and monthly payment. Amounts are stored as
decimal strings, so totals carry no float rounding.

## Figures and ratios

- **Totals:** assets, liabilities, net worth, liquid assets, short-term liabilities, invested
  assets (investments, retirement, crypto, business), monthly debt payments and annual
  interest (Σ balance × APR).
- **Emergency fund:** liquid assets ÷ monthly expenses, in months.
- **Debt to assets:** liabilities ÷ assets.
- **Debt to income:** monthly debt payments ÷ monthly income.
- **Savings rate:** (income − expenses) ÷ income.
- **Liquidity ratio:** liquid assets ÷ short-term liabilities.
- **Invested share** and **balance-weighted APR**.

A ratio is left empty when its inputs are missing. The page colours common thresholds (for
example, an emergency fund under 3 months, or debt-to-income above 43%); these are rules of
thumb, not advice.

## Importing

**Import & transactions** fills the sheet from statements, exports, P&L reports and positions via the
ledger microservice. It uses rules only and never an AI model; see docs/ledger.md.

## History

Every change to a sheet records that day's snapshot, replacing an earlier one from the same
day. **Record today's snapshot** revalues market-priced holdings without changing anything.
The page charts net worth, assets and liabilities from the second day on.

## API

- `GET /v1/balance-sheets/catalog`: categories, valuation methods and currencies.
- `GET /v1/balance-sheets` lists sheets with their net worth; `POST /v1/balance-sheets` takes
  `{name, currency, monthly_income, monthly_expenses}`.
- `GET`, `PATCH` (`name`, `monthly_income`, `monthly_expenses`) and `DELETE` on
  `/v1/balance-sheets/<id>`. `GET` returns the sheet valued now, with totals, categories,
  allocation, ratios and notes.
- `POST /v1/balance-sheets/<id>/items` adds an item, and `PATCH` or `DELETE` on
  `/v1/balance-sheets/<id>/items/<item_id>` changes or removes one. Each returns the revalued
  sheet. An item's kind (asset or liability) can't be changed.
- `GET /v1/balance-sheets/<id>/snapshots` returns the history; `POST` records today's snapshot.
