# Ledger: statement and transaction import

The ledger is a separate microservice that reads bank and credit card statements, transaction
exports, P&L reports and brokerage positions, and turns them into suggested balance-sheet
changes. You use it from **Portfolio › Balance sheet › Import & transactions**.

The code:
- `quanterm/ledger/`: readers, detection, categorisation, inference, store and service
- `services/ledger/`: the HTTP service
- `frontend/app/api/ledger/`: the proxy
- `frontend/components/ledger-panel.tsx`: the UI

## Privacy

- **No AI model.** Parsing, detection and categorisation are deterministic rules. No language
  model, cloud API or outside service sees the files or the transactions (`/health` reports
  `"llm": false`).
- **Files are not kept.** Each upload is read in memory and discarded. The ledger stores the
  normalised transactions, positions and figures, plus a SHA-256 fingerprint of the file so
  the same file can't be imported twice.
- **Its own local database:** `QUANTERM_LEDGER_DB_PATH`, default `artifacts/ledger.sqlite3`. The
  service binds to localhost by default.
- **It only talks to the Balance Sheet API**, to check that a sheet exists and to apply the
  suggestions you accept.
- **Deleting a balance sheet** also deletes everything imported for it.

## Running it

```bash
.venv/bin/python -m services.ledger      # http://127.0.0.1:5004 (QUANTERM_LEDGER_HOST / QUANTERM_LEDGER_PORT)
```

The ledger needs the main API (`QUANTERM_API_URL`, default `http://127.0.0.1:5001`). The
frontend reaches the ledger at `QUANTERM_LEDGER_URL` (default `http://127.0.0.1:5004`).

In Docker Compose, the `ledger` service runs from the API image with its data on the
`ledger-data` volume. If the ledger isn't running, the Import tab says so and shows the command.

## What it reads

| Format | Notes |
|---|---|
| CSV / TSV | Delimiter and encoding are detected. Lines above the header (account name, statement period) are read for account details. |
| Excel (.xlsx) | Every worksheet. |
| PDF | Text-based bank and credit-card statements. Transactions are read from lines that begin with a date and end with an amount; brokerage-position and spreadsheet-style PDFs fall back to their ruled tables. Needs the optional `pdfplumber` dependency (`quanterm[connectors]`). |
| OFX / QFX | Bank (checking, savings, money market), credit card and investment statements, in SGML (1.x) or XML (2.x). |

Scanned, image-only PDFs hold no extractable text and old `.xls` files are rejected, both with a message to download CSV, Excel or OFX instead.

### Statements the rules cannot read (optional local model)

Some PDFs lay transactions out in ways the line rules miss. Start the ledger service with `QUANTERM_LEDGER_LLM=1`
and, when the rules recognise no transactions in a PDF, the configured chat model (`quanterm.llm.config`) reads the
extracted text and returns the transactions. Its answer is **conformed** — dates and amounts are re-parsed with the
same normalisers, rows missing a date, amount or description are dropped — and it is only ever a proposal you accept.
With the `ollama` provider the statement text stays on this machine; with the `anthropic` provider it is sent to the
Claude API. The fallback is off unless the flag is set; `GET /health` reports `llm`.

Each table is classified by its header vocabulary:
- **Transactions:** a date, a description, and an amount or debit/credit columns. Running
  balances, bank categories and transaction types are used when present.
- **Holdings:** a symbol, and a quantity or value. Totals rows are skipped, and money-market
  and core-cash positions become cash.
- **P&L reports:** rows such as Total Income, Total Expenses and Net Income. A Total column or
  month columns give the period; otherwise the period is read from the title ("January –
  September 2026").

Normalisation:
- **Amounts** like `$1,234.56`, `(12.00)`, `45.10 DR` and `1.234,56` are all understood.
- **Day-first dates** are detected.
- **Signs.** Card exports that show charges as positive are flipped, so every amount reads as
  money in (+) or out (−). With unsigned amounts, a running balance decides the sign.
- **Accounts** get their kind (checking, savings, credit card, brokerage or retirement), their
  institution and their last four digits from the file name, preamble, account column or OFX
  account id. Later statements for the same account match by those details.

## Categories

The first matching rule wins:
1. **Your rules.** "Description contains X → category". Setting a category with *always* ticked
   creates one.
2. **The bank's own category column.**
3. **Built-in rules** for payroll, card payments, transfers, investing, mortgage and rent,
   loans, groceries, dining, transport, subscriptions, utilities, insurance and more.

A category you set by hand is never overwritten.

Each category counts as income, an expense or a transfer. Card payments, transfers between
your accounts and money moved to brokerages are transfers, so they aren't counted twice. Money
coming in that matches a spending category (a store refund) reduces spending.

## Suggestions

| From | Suggestion | Confidence |
|---|---|---|
| Bank account with a running balance or OFX ledger balance | Cash asset at the ending balance | high |
| Credit card with a balance | Credit-card liability for the balance owed | high |
| Credit card without a balance | Credit-card liability; you enter the balance | low |
| Positions | One holding per ticker (valued at market quotes), plus cash; retirement accounts are categorised as retirement | high |
| P&L report | Monthly income and expenses for the sheet | medium |
| All transactions | Monthly income and expenses: the average of complete months, with transfers excluded | high with 3+ complete months |
| Recurring mortgage, car or student loan payments | A liability with that monthly payment; you enter the balance owed | medium |

Nothing changes until you apply a suggestion. When you do:
- the item is created through the Balance Sheet API and linked to its account or holding;
- a later statement for the same account suggests an **update** of that item, not a new one;
- a newer suggestion replaces an older pending one for the same account;
- a fact the sheet already has isn't suggested again.

A loan's balance is asked for only once. After that, payment changes update the linked item.

## API (ledger service)

All sheet routes are under `/v1/ledger/sheets/<sheet_id>`:
- `POST /documents`: multipart upload, field `files`, up to 20 files of 5 MB each. Returns a
  result per file.
- `GET /documents`, `DELETE /documents/<id>`: deleting removes the file's transactions and pending suggestions.
- `GET /accounts`.
- `GET /transactions?account=&category=&start=&end=&q=&limit=`.
- `PATCH /transactions/<id> {category, remember}`.
- `GET /summary`: monthly cash flow, averages, categories, recurring payments and accounts.
- `GET /proposals?status=`, `POST /proposals/<id>/apply {overrides}`, `POST /proposals/<id>/dismiss`, `POST /proposals/apply {ids}`.
- `GET` and `POST /rules`, `DELETE /rules/<id>`.
- `DELETE /`: forget everything imported for the sheet.

Also `GET /health` and `GET /v1/ledger/catalog`.
