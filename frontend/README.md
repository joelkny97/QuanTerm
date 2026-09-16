# QuanTerm frontend

Lightweight Next.js interface for the Python research engine. Charts use a shared Highcharts component with the official React integration; styles use plain CSS.
The runtime dependencies are React, Next.js, Highcharts and its official React integration.
Requires Node.js 22.6+ (including the TypeScript unit-test runner).

From the repository root, install Python web dependencies and start one API process:

```sh
.venv/bin/python -m pip install -e '.[web,dev]'
.venv/bin/python -m flask --app services.api run --host 127.0.0.1 --port 5001 --no-reload
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:3000. `QUANTERM_API_URL` defaults to
`http://127.0.0.1:5001`; override it in `.env.local` using `.env.example`.
The variable is server-only. Browser requests go through an allowlisted Next.js
proxy to Flask; portfolio accounting, strategies, curves, and risk calculations
remain in `quanterm`, with no dependency on either web framework.

Import CSV or JSON with `symbol,timestamp,open,high,low,close,volume` fields.
JSON arrays, `{ "rows": [...] }`, and exported report `inputs` are accepted.
Use one symbol and raw daily bars without corporate actions, at most 2,000 rows
and 900 KB. The default data is synthetic. Reports include the data, configuration,
input hash, assumptions, fills, portfolio snapshots, and performance curves.
Importing an exported report loads its **data**; configure strategy parameters
separately. Historical, options and tick-stream screens, plus the homepage Live data view, fetch provider
data through Python. No real orders are placed.

Backtests are submitted to `POST /v1/backtests/jobs`. Poll `GET /v1/jobs/<id>`
and retrieve completed reports at `GET /v1/runs/<id>`. `GET /v1/jobs` lists recent
runs. The existing synchronous `/v1/backtests` endpoint remains available.
The API accepts eight active jobs across two threads and retains up to twenty
job objects in process memory. A full queue returns 503 with Retry-After. Completed
reports and books are saved to SQLite; only in-flight/failed jobs are process-local. Use one API process for this local,
unauthenticated workspace; the worker pool is not a distributed queue.

```sh
npm test
npm run typecheck
npm run build
npx playwright install chromium
npm run test:e2e
```

Browser tests start Flask on port 5301 and the production Next.js build on 3300;
run the build first and keep those ports free. For normal production-mode local
usage, `npm run build` followed by `npm start` serves on port 3000.

For environment creation, actual Yahoo downloads, and the verified three-year
AMZN example, see [Setup and real-data backtesting](../docs/setup-and-backtesting.md).

See [API sources and persistent workspace](../docs/api-workspace.md) for feed setup,
watchlists, database storage, formats, and all CLI-equivalent screens.

Follow the [optimized architecture design principle](../docs/design-principles.md). Use plain React components and local CSS; avoid adding runtime libraries solely for styling.
