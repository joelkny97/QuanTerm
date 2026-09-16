# Setup and real-data backtesting

Run these commands from the repository root unless a step says otherwise.
This guide describes working functionality, including a real Yahoo download and
backtest verified on September 16, 2026 UTC. Generated market data and reports
live in the Git-ignored `artifacts/` directory. Development plans remain ignored.

## 1. Install the Python and frontend environments

Requirements: Python 3.9+ and Node.js 22.6+ with npm. The checked-in frontend
lockfile pins its dependencies. No database, Docker, Redis, brokerage account,
or LLM key is needed for this workflow.

```sh
cd /Users/joelkinny/Workspace/QuanTerm
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev,web]'
python --version
node --version
npm --version
```

If `.venv` already exists, activate it without recreating it. On Windows, use
`.venv\Scripts\Activate.ps1` in PowerShell instead of `source`.

```sh
cd frontend
npm ci
cp .env.example .env.local
cd ..
```

`frontend/.env.local` should contain:

```dotenv
QUANTERM_API_URL=http://127.0.0.1:5001
```

This is a server-side setting. Keep provider credentials out of frontend code
and `NEXT_PUBLIC_*` variables. The supplied Yahoo example has no API key.

## 2. Start Flask and Next.js

Terminal one, from the repository root:

```sh
source .venv/bin/activate
python -m flask --app services.api run --host 127.0.0.1 --port 5001 --no-reload
```

Terminal two:

```sh
cd /Users/joelkinny/Workspace/QuanTerm/frontend
npm run dev
```

Open **http://127.0.0.1:3000**. The page should show **API connected**.
The old minimal Flask form is available at http://127.0.0.1:5001.

```sh
curl http://127.0.0.1:5001/health
curl http://127.0.0.1:3000/api/health
```

Both should return `{"status":"ok"}`. For a production-mode frontend build,
stop its dev server, run `npm run build`, then `npm start` inside `frontend`.
This remains a local research setup without authentication. Completed reports
and books persist in SQLite. Use one API process for in-flight jobs.
See [the expanded workspace guide](api-workspace.md) for sources and storage.

Architecture:

```text
Browser → Next.js /api proxy → Flask job API → quanterm research engine
                                                ↓
                                  strategy → simulated broker → portfolio book
Python CLI → data feed → saved OHLCV → same research engine
```

## 3. Fetch actual historical data

The verified example uses AMZN and three full calendar years. It is an engineering
example, not a universe selection method or a claim of investment suitability.
The returned data for this interval has no reported dividends/splits and no
changing close-adjustment factor. The current engine rejects unsupported actions.

```sh
mkdir -p artifacts/real-data
python -m quanterm.cli.download_yahoo_history \
  --symbol AMZN \
  --start 2023-01-01 \
  --end 2026-01-01 \
  --output artifacts/real-data/AMZN-2023-2025.csv
```

Use the following day's midnight as the end boundary to include the final
requested session: `2026-01-01` includes December 31, 2025. These commands
normalize dates before making the Yahoo request. The verified file contains
**752 bars**, January 3, 2023 through December 31, 2025, including OHLCV and
adjusted close. Retain both raw and adjusted fields and corporate-action columns;
do not delete them to get past a validation error.

The command fetches actual provider data over the network. Subsequent backtests
can use this CSV without Yahoo being available. This is a local snapshot,
not an automatic fallback database. Yahoo can revise historical data, so retain
the downloaded file and report hash when comparing experiments.

## 4. Backtest the saved data

```sh
python -m quanterm.cli.backtest \
  --input artifacts/real-data/AMZN-2023-2025.csv \
  --symbol AMZN \
  --strategy moving_average --fast 20 --slow 50 \
  --initial-cash 100000 \
  --commission-bps 5 --slippage-bps 5 \
  --max-weight 0.8 \
  --output artifacts/real-data/AMZN-sma20-50.json
```

Five basis points means 0.05% per fill. Slippage changes the execution price;
commission is additionally charged on filled notional. Sharpe uses 252 periods
per year and a zero risk-free period return unless overridden.

The CLI is not subject to the web API's 2,000-bar request cap, but it materializes
bars and reports in memory. Longer intervals still require supported corporate
actions, sufficient memory, ordered bars, and appropriate data quality checks.

Alternatively, fetch and backtest in one command using the credential-free
example config:

```sh
python -m quanterm.cli.backtest \
  --config configs/research_yahoo.example.yaml --source yahoo_daily \
  --symbol AMZN --start 2023-01-01 --end 2026-01-01 \
  --fast 20 --slow 50 --initial-cash 100000 \
  --commission-bps 5 --slippage-bps 5 --max-weight 0.8 \
  --output artifacts/real-data/AMZN-fetched-run.json
```

The first approach retains the original downloaded rows separately. The direct
approach includes normalized replay inputs in the report and runs the existing
DataManager quality checks before research.

## 5. Run the real data in the browser

1. Start Flask and Next.js as above.
2. In **Strategy lab**, select **Import** and choose
   `artifacts/real-data/AMZN-2023-2025.csv`.
3. Set symbol **AMZN**, strategy **Moving-average trend**, fast **20**, slow **50**,
   initial capital **100000**, commission **5**, slippage **5**, allocation **80**.
4. Select **Run backtest**. Inspect equity/drawdown, final portfolio book, and
   execution ledger. **Export JSON** saves the complete report.

You can also fetch directly from **Historical data** or **Live data** and select
**Use in backtest**. The Python CLI remains available for offline workflows. CSV/JSON imports are limited to 2,000 rows and 900 KB;
the Flask request limit is 1 MB. Use the CSV for this example: full reports can
exceed the import limit. Importing a report loads its data, not its configuration.

Runs are submitted through `POST /v1/backtests/jobs`, polled at
`GET /v1/jobs/<id>`, and retrieved at `GET /v1/runs/<id>`. Up to eight active jobs
are accepted across two threads, with twenty job objects retained in memory.
Completed reports and books persist in SQLite across restarts. A queue-full response is HTTP 503 with Retry-After.

## 6. Inspect results and export your trading records

The full report already contains:

| Field | Contents |
| --- | --- |
| `manifest` | Configuration, source label, normalized-input hash, assumptions |
| `inputs`, `features` | Replay bars, returns, moving averages, volatility |
| `signals` | Timestamped target weights and strategy reasons |
| `fills` | Simulated executions, signed requested/filled shares, price, fee |
| `snapshots` | Daily cash, shares, equity, average cost and P&L |
| `curves`, `metrics`, `benchmark_metrics` | Performance comparison |
| `pending_signal` | Final target with no following bar, if present |

Export separate CSVs and prove the saved inputs reproduce the result:

```sh
python - <<'PY'
import csv
import json
from pathlib import Path
from quanterm.research import ResearchConfig, research_backtest

root = Path('artifacts/real-data')
report = json.loads((root / 'AMZN-sma20-50.json').read_text())
for name in ('signals', 'fills', 'snapshots'):
    rows = report[name]
    if not rows:
        print(f'No {name} to export')
        continue
    with (root / f'AMZN-{name}.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

replay = research_backtest(
    report['inputs'], ResearchConfig(**report['manifest']['config']),
    source=report['manifest']['source'],
)
assert replay == report
print(json.dumps(report['metrics'], indent=2))
print('Identical replay; CSV tables exported.')
PY
```

The replay equality check assumes the same engine/dependency versions. Store the
file, config, and software version with any experiment intended for later comparison.

### Verified run

| Measurement | SMA 20/50 | Engine buy-and-hold benchmark |
| --- | ---: | ---: |
| Total return | 45.98% | 124.49% |
| Sharpe | 0.767 | 1.189 |
| Maximum drawdown | 18.92% | 25.21% |
| Ending equity | $145,981.45 | $224,489.84 |
| Commission fees | $728.16 | $192.37 |

The strategy produced 703 target signals and 421 fills. It finished in cash.
The benchmark uses the same 80% target cap and costs; it is **not** a fully
invested, untouched buy-and-hold position. Both strategies emit target allocations
each eligible close and may rebalance daily, including small share adjustments.
A fill count is not the number of independent trades or round trips.

These are single-symbol historical simulation results, not out-of-sample evidence.
The SMA strategy underperformed its benchmark in this interval. Sessions use
assumed 09:30–16:00 hours; missing sessions and early closes are not reconciled.
There is no volume-participation constraint, spread model, market impact, or
point-in-time universe/survivorship correction. Split/dividend accounting and
multi-asset portfolios are not implemented. New parameter choices should be
validated on a separate interval rather than optimized against these results.

## 7. Portfolio books, trading orders, and exchange order books

The current **portfolio book** tracks holdings and cash. Its **execution ledger**
is the list of simulated fills. A signal is a target weight, not an exchange order:
position size is determined using the following supplied open and available cash.
There is no submitted/accepted/cancelled order lifecycle or persistent open-order
registry today. A requested/filled quantity difference is constrained sizing;
the engine does not keep the remainder as a resting order.

To extend this into order management, keep an independent execution module between
signals and the portfolio book. It would own stable order IDs, side/quantity,
order type, limit/stop prices, time in force, timestamps, status transitions,
partial fills and cancellation. The portfolio book would continue consuming fills;
Flask and Next.js would only submit requests and display state. This is an extension
boundary, not functionality claimed by this example.

An **exchange order book** contains bid/ask depth and changes to resting liquidity.
Daily Yahoo OHLCV cannot reconstruct it. Depth research needs a feed with snapshots
and sequenced updates, venue/time metadata, gap recovery, and an execution model
for spread, queue position and partial fills. Nasdaq documents the scope of its
[TotalView depth feed](https://www.nasdaq.com/products/data/equities/nasdaq-totalview).
Do not manufacture depth from OHLCV or interpret the next-open simulator as a
limit-order matching engine.

For historical-to-live research, the existing `StrategyRunner.on_bar(bar, now=...)`
can accept completed bars after historical warm-up. A quote is not a completed
bar. Live session hosting, order routing, persisted books and restart reconciliation
remain outside this setup; no real orders are sent.

## 8. Verification and troubleshooting

```sh
# Repository root, activated Python environment
python -m pytest -q

# Frontend
cd frontend
npm test
npm run typecheck
npm run build
npx playwright install chromium
npm run test:e2e
```

Browser tests start their own Flask/Next processes on ports 5301/3300. Keep those
ports free. Normal development uses 5001/3000 and can stay running.

- **API offline:** check Flask's terminal, `/health`, and the server-side API URL.
  Restart Next after changing `.env.local`.
- **Import error / HTTP 413:** use the downloaded CSV; split oversized research
  into explicit experiments or use the CLI. JSONL is supported by the Python
  file loader, but browser JSON imports must be an array or report object.
- **Corporate-action error:** use an interval without unsupported events or add
  proper action accounting. Do not remove adjustment/event columns as a workaround.
- **Yahoo 401/429/network failure:** retain the error and retry later as appropriate;
  use the saved CSV for reproducible offline research. A provider error should
  never silently substitute synthetic data.
- **No fills:** inspect warm-up length, target signals, starting cash and allocation.
  A final signal cannot fill without a later supplied bar.
- **Missing run after restart:** completed runs are saved in SQLite. Check that
  `QUANTERM_DB_PATH` is unchanged. In-flight runs interrupted by shutdown must be
  resubmitted. Filesystem exports also survive restarts.
