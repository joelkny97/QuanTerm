# Users, roles and private data

This guide is for whoever runs QuanTerm. Everything you **save** is private to your account. **Market data** is shared, so a quote or filing fetched for one user is reused for everyone.

| Private to each user | Shared by everyone |
|---|---|
| Backtest runs, portfolio and order books, paper backtests, multi-asset books | Quotes and the daily price history cache |
| Datasets and imports, the watchlist | SEC filings, fundamentals and events cache |
| Research sessions and results, strategies, ML models, forecasts | News, social posts and their embeddings |
| Armed strategies and live signals, live sessions | Options metrics |
| Balance sheets, snapshots and ledger imports | The universe graph (market entities only) |
| Notebooks, notebook runtimes, bulk downloads, assistant analyses, jobs | |

## Signing in

The public pages follow the usual pattern: **Sign in**, **Create account** and **Forgot password?**. They never mention administrators or setup.

- **Signed out:** only the market home page (`/`), `/login` and `/reset-password` are open. Every other page goes to sign-in and comes back afterwards.
- **Create account:** people choose **analyst**, **researcher** or **developer**. The admin role is never offered. `QUANTERM_SIGNUP` controls sign-up:
  - `open` (the default): accounts work at once;
  - `approval`: accounts wait until an admin activates them;
  - `off`: no sign-up.

  Sign-ups are limited to 10 per hour per address.
- **Forgot password:**
  - Anyone can ask for a reset by username or email. The reply is the same whether or not the account exists.
  - The link (`/reset-password?token=…`) works once, for one hour, and resetting signs the user out everywhere.
  - Delivery depends on configuration:
    - **Email**, with `QUANTERM_SMTP_HOST` set (plus optional `QUANTERM_SMTP_PORT`, `QUANTERM_SMTP_USER`, `QUANTERM_SMTP_PASSWORD`, `QUANTERM_SMTP_FROM`, and `QUANTERM_SMTP_TLS=0` to skip STARTTLS). Links point at `QUANTERM_APP_URL` (default `http://localhost:3000`).
    - **The API server log**, without SMTP or when the account has no email, so the operator can pass the link on. The Users page also marks the account **reset requested**.
- **Your own account:** **Your account** in the avatar menu (top right, `/account`) changes your display name, email or password. Changing your password needs the current one.

## Administration

- **The first administrator** is created once on the server with the admin console:
  ```bash
  python -m quanterm.auth create-user <name> --role admin        # prompts for the password
  ```
  Anything saved before users existed (including single-user data) is given to this first admin.
- **After that,** admins manage everything from **Settings → Users & roles** (`/settings/users`, also in the avatar menu). They can:
  - add users with any role, including admin;
  - change roles, deactivate or reactivate accounts, reset passwords;
  - delete a user's saved work, or the user and their work.

  Two safeguards apply: you cannot delete or deactivate yourself, and at least one active admin must remain. Deactivating or resetting someone's password signs them out everywhere.

### Flask-Admin console

Administrators also have a server-rendered console at **`/admin/`**: open it with **Open admin console ↗** on the Users & roles
page, or browse to it directly. Next.js serves it on the app's own address (`proxy.ts` forwards `/admin/*` to the API), so
the same sign-in applies. Signed-out visitors are sent to the sign-in page, and anyone without `users.manage` gets a 403.

| View | What admins can do |
|---|---|
| Overview | accounts per role, active sessions, open password resets |
| Users | search, sort, create, edit (role, active, display name, email, new password), delete with their data; bulk activate, deactivate, sign out everywhere |
| Roles | read-only list of roles and permissions (defined in `quanterm/auth/roles.py`) |
| Sessions | every active sign-in (browser, last seen); deleting one signs that browser out |

Every change goes through the same `AuthStore` as the app, so the same rules and safeguards apply. Forms carry a CSRF token
(Flask-Admin `SecureForm`, signed with a key derived from the server secret). The first administrator still comes from
the command line.

The console also has **Tracing**:

- **Settings:** turn assistant tracing on or off, and set the Langfuse host, keys and gate URL. The secret key is encrypted
  and never shown back.
- **Assistant A/B:** choose which assistant implementation answers (A, B or a split) and compare them; see [assistant.md](assistant.md#ab-mode).
- **Open Langfuse:** the only way into the self-hosted Langfuse UI. See [assistant.md](assistant.md#tracing-with-langfuse).

### Command line

The command-line admin tool works without the web app, using the same `.env` settings as the API:

```bash
python -m quanterm.auth status | list-users
python -m quanterm.auth set-role bob analyst
python -m quanterm.auth reset-password bob
python -m quanterm.auth deactivate bob      # or: activate bob
python -m quanterm.auth delete-user bob     # --keep-data keeps their saved work
printf '%s\n' "$PASSWORD" | python -m quanterm.auth create-user ci --role admin --password-stdin --if-missing   # scripts
```

In Docker, prefix these with `docker compose exec api`.

## Roles

| Permission | admin | developer | researcher | analyst |
|---|:-:|:-:|:-:|:-:|
| `market.read`: markets, quotes, fundamentals, events, news | ✓ | ✓ | ✓ | ✓ |
| `data.fetch`: price history, quotes, option chains, bulk downloads | ✓ | ✓ | ✓ | ✓ |
| `research.run`: research, statistics, ML training, forecasts, event studies | ✓ | ✓ | ✓ | ✓ |
| `backtest.run`: backtests and paper backtests | ✓ | ✓ | ✓ | ✓ |
| `work.save`: save, edit and delete your own work | ✓ | ✓ | ✓ | ✓ |
| `portfolio.manage`: portfolio books, balance sheets, ledger imports | ✓ | ✓ | ✓ | ✓ |
| `assistant.use`: the assistant | ✓ | ✓ | ✓ | ✓ |
| `data.import`: connectors (files, URLs, FRED, crypto) | ✓ | ✓ | ✓ | |
| `signals.arm`: live paper signals and live sessions | ✓ | ✓ | ✓ | |
| `code.run`: custom SDK code, notebooks, notebook runtimes | ✓ | ✓ | | |
| `universe.build`: build the shared graph, embed shared news | ✓ | ✓ | | |
| `shared.delete`: clear shared caches | ✓ | | | |
| `users.manage`: users, roles, deleting any user's data | ✓ | | | |

The matrix lives in `quanterm/auth/roles.py` and is re-seeded into the database on every start. The permission each route needs is set in `services/api/auth.py` (`RULES`).

## How it works

- **Tables.** Users and roles are normalized tables in the research database:
  - `roles`, `permissions` and `role_permissions`;
  - `users` (foreign key to `roles`);
  - `user_sessions` and `password_resets` (foreign keys to `users`).
- **Secrets.**
  - Passwords are **Argon2id** hashes (`argon2-cffi`, RFC 9106 parameters: 64 MiB, 3 passes, 4 lanes), OWASP's first
    recommendation. Older werkzeug scrypt or PBKDF2 hashes still verify and are rehashed to Argon2id at the user's next sign-in.
  - **Flask-Login** resolves the signed-in user on every request (`current_user`), from the session token.
  - Session tokens (14 days) and reset tokens (one hour, single use) are random. Only their SHA-256 is stored.
- **Ownership.** Every table of saved work has an `owner_id` column holding the owner's `users.id`.
  - Stores read the signed-in user from the request (`quanterm/auth/context.py`): reads return only your rows, and writes stamp you as the owner.
  - Background work runs as the user who started it: jobs, Celery tasks, the live-signal scheduler, notebook runs, bulk downloads and assistant analyses.
- **The browser.**
  - Next.js keeps the session in an HttpOnly cookie (`qt_session`) and forwards it to the API and the ledger as `Authorization: Bearer …`.
  - `frontend/proxy.ts` gates pages.
  - The ledger asks the API whether you own a balance sheet before touching its imports.
- **Single-user mode.** `QUANTERM_AUTH=off` turns sign-in off: every request acts as the built-in `local` administrator. The test suite runs this way, except `tests/test_users.py`.

## Start over with a clean slate

This deletes every user and everything saved. Market-data caches are kept unless you ask otherwise.

1. **Stop everything:** the API, the ledger (`python -m services.ledger`), any Celery workers and the Next.js server.
2. **Preview** what would be deleted (nothing is removed without `--yes`):
   ```bash
   .venv/bin/python -m quanterm.auth reset
   ```
   It lists:
   - the research database (users, sessions, runs, books, datasets, research, models, forecasts, signals, balance sheets, notebooks, jobs) with its `-wal`/`-shm` files;
   - the ledger database;
   - `artifacts/models`, `artifacts/bulk` and `artifacts/notebooks`, and the notebook token key.
3. **Delete:**
   ```bash
   .venv/bin/python -m quanterm.auth reset --yes                         # users and saved work
   .venv/bin/python -m quanterm.auth reset --include-market-data --yes   # also the price/SEC cache and the universe graph
   ```
   Sample data (`artifacts/real-data`) and strategy code (`user_strategies/`) are never touched. With `DATABASE_URL` on Postgres, the same command drops the user and saved-work tables (and the shared ones with `--include-market-data`).
4. **Create the first administrator:**
   ```bash
   .venv/bin/python -m quanterm.auth create-user <your-name> --role admin
   ```
5. **Start the services again.** Sign in, then add people from **Users & roles**, or let them use **Create account**.

**With Docker:**

```bash
docker compose down
docker volume ls                                    # find the project's volume names
docker volume rm <project>_postgres-data <project>_ledger-data <project>_model-artifacts <project>_notebook-work <project>_notebook-secrets
# add <project>_neo4j-data to also drop the shared universe graph
docker compose up -d
docker compose exec api python -m quanterm.auth create-user <your-name> --role admin
```

Docker settings go in `.env.docker.local`: `QUANTERM_AUTH`, `QUANTERM_SIGNUP`, `QUANTERM_SECURE_COOKIES=1` behind HTTPS, and the SMTP variables above.

## Limits

- **Notebooks run code with the server's privileges.** Each user gets their own kernel and folder on the local notebook server (`users/<id>/`), but that isolation is not a security boundary. Grant `code.run` only to people you trust.
- **The universe graph is shared** and holds market entities only. Users' books and armed strategies are left out of it whenever sign-in is on.
- **In-progress work lives in API memory.** Bulk downloads, assistant analyses, notebook tasks and the local job queue are scoped per user but forgotten on restart. Saved results persist.
