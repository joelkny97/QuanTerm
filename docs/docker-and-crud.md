# Docker setup and saved-object management

## Start the stack

Install Docker Engine/Desktop with Compose v2, then from the repository root:

```sh
cp docker/env.example .env.docker.local
openssl rand -hex 24
# Replace POSTGRES_PASSWORD in .env.docker.local with the generated hex value.
docker compose --env-file .env.docker.local up --build -d
docker compose --env-file .env.docker.local ps
```

Open **http://localhost:3000**. `WEB_PORT` changes the host port. Compose installs Python/Flask, Gunicorn, NumPy, PyArrow, psycopg and the existing provider dependencies in the API image, and Node 22 plus npm dependencies in the frontend image. PostgreSQL 17 runs as a separate service with a named volume. No host Python or Node installation is required.

The default stack exposes only the frontend, on localhost. Flask and PostgreSQL communicate on the private Compose network. This remains a single-user workspace without application authentication; configure authentication before exposing it beyond your machine. Keep the password URL-safe (the hex generator above does this). Put optional `ALPHAVANTAGE_API_KEY` in the same ignored environment file; Yahoo sources need no key. Provider availability and rate limits still apply.

The API uses one Gunicorn worker and eight threads because live sessions and queued jobs are process-local. Completed data/reports persist in PostgreSQL. Restarting the API loses pending jobs and live subscriptions. Do not scale workers/replicas until those components move to a shared queue/session service.

Health checks verify PostgreSQL readiness, the Flask database connection, and the frontend proxy. Compose waits for healthy dependencies before starting consumers, following [Docker's startup-order guidance](https://docs.docker.com/compose/how-tos/startup-order/).

```sh
# Logs / stop (keeps the database volume)
docker compose --env-file .env.docker.local logs -f api frontend
docker compose --env-file .env.docker.local down

# Run real PostgreSQL integration tests in an isolated temporary schema
docker compose --env-file .env.docker.local --profile test run --build --rm tests

# Back up the database while the stack is running
docker compose --env-file .env.docker.local exec -T db pg_dump -U quanterm -d quanterm -Fc > quanterm.dump
# Restore into a new empty database, not over an active workspace
docker compose --env-file .env.docker.local exec -T db pg_restore -U quanterm -d quanterm --no-owner < quanterm.dump
```

`docker compose down -v` permanently removes the database volume; ordinary `down` preserves it. PostgreSQL creates credentials only on first initialization: changing the env file later does not rotate an existing database password. Keep backups outside Docker volumes.

## Local development

SQLite remains the default. To use an existing PostgreSQL database outside Docker:

```sh
.venv/bin/pip install -e '.[web,data,postgres]'
export DATABASE_URL='postgresql://user:password@localhost:5432/quanterm'
.venv/bin/python -m flask --app services.api run --port 5001
```

`DATABASE_URL` takes precedence over `QUANTERM_DB_PATH`. Tables are created on startup. Existing SQLite files are not migrated automatically: this starts a separate database. Export/reimport datasets through the UI; keep the SQLite file for prior books/reports. Compressed JSON payloads use PostgreSQL BYTEA or SQLite BLOB. Transactions use [psycopg connection contexts](https://www.psycopg.org/psycopg3/docs/basic/transactions.html); read-modify-write operations use explicit table locks on PostgreSQL and immediate transactions on SQLite to prevent lost updates. The current table-level locking favors correctness over high write throughput.

## CRUD operations

Open **Manage objects** in the navigation. Select an object type and record, edit the allowed JSON fields, then save or delete. Existing create/import screens remain linked from this page. Deletion asks for confirmation in the UI.

| Object | Create/read | Update/delete |
| --- | --- | --- |
| User strategies | POST/GET `/v1/strategies`, GET `/v1/strategies/<id>` | PATCH/PUT/DELETE `/v1/strategies/<id>` |
| Datasets | POST/GET `/v1/datasets`, GET `/v1/datasets/<id>`; provider/import routes | PATCH/PUT/DELETE `/v1/datasets/<id>` |
| Paper books | POST/GET `/v1/portfolio-books`, GET `/v1/portfolio-books/<id>` | PATCH/PUT/DELETE `/v1/portfolio-books/<id>` |
| Instruments/pending orders | Existing POST book actions; read in book | PATCH/DELETE `/v1/portfolio-books/<id>/(instruments|orders)/<item-id>` |
| Generated portfolio/execution books | Backtest creates records; GET `/v1/books`; named copies via POST `/v1/portfolios` | PATCH/PUT/DELETE `/v1/books/(portfolios|orderbooks)/<id>` |
| Research reports | Backtest creates records; GET `/v1/reports`, GET `/v1/runs/<id>` | PATCH/PUT/DELETE `/v1/runs/<id>` |
| Paper reports | Paper backtest creates records; GET `/v1/paper-runs`, GET `/v1/paper-runs/<id>` | PATCH/PUT/DELETE `/v1/paper-runs/<id>` |

PUT and PATCH both update the supplied editable fields; they do not replace accounting or simulation records wholesale. Watchlist creation/listing/removal remains available through the market monitor and existing `/v1/watchlist` endpoints.

- Strategies accept `name`, `definition`, and optional expected `revision`. Updates increment revision; stale revisions are rejected. Built-ins cannot be edited or deleted. Previously submitted runs keep the resolved definition snapshot.
- Datasets accept `name`, `symbol`, `source`, `interval`, and `rows`. OHLCV readiness is recalculated after updates; corporate-action or invalid bars cannot retain a stale backtest-ready flag. Existing reports retain their captured rows. Provider provenance must be maintained by the user when replacing data.
- Paper books accept `name`; starting `cash` can change only before orders/fills exist. Deleting a paper book retains its saved backtest reports, discoverable in the global paper-report list.
- Instruments can change only without holdings/order history. Only pending orders can be edited or deleted; filled/cancelled audit history cannot be rewritten. Entire-book deletion is explicit and removes that working book's embedded order/fill history.
- Generated books and reports accept `name` only. Simulation calculations remain captured output. Deleting a research report deletes its generated/named portfolio and execution books in the same transaction. Deleting a generated book alone leaves the report intact. Cached completed results are invalidated so deleted reports do not reappear.

## Verification

The ordinary test suite exercises SQLite CRUD and the SQL adapter. `tests/test_postgres.py` is an opt-in real PostgreSQL test using `TEST_POSTGRES_URL`; it covers CRUD, quote upserts, and concurrent fills in a disposable schema. The Compose test service supplies this URL. A skipped integration test does not establish PostgreSQL runtime compatibility.
