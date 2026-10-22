# ML lab notebooks

**Research → ML model → Notebook · Jupyter** is a notebook editor inside the ML lab. Use it to:
- explore data on a small Jupyter server next to QuanTerm;
- run heavy training on a GPU runtime you rent or already have;
- import the trained model back into the registry, where it can be scored and backtested like a built-in model.

## Runtimes

| Runtime | What it is | Credentials |
|---|---|---|
| This computer · CPU | A Jupyter server on the QuanTerm machine, for exploratory analysis. Capped at a few CPU threads; cells stop after 5 minutes (`QUANTERM_NOTEBOOK_LOCAL_TIMEOUT`). In Docker it is the `notebook` service (2 CPUs, 4 GB). | none |
| Google Colab or Kaggle | A GPU notebook running a Jupyter server behind a temporary Cloudflare tunnel. QuanTerm shows the setup cell to paste; it prints a URL and token. | URL + token |
| JupyterHub | Your user server on a hub (university, company). | hub URL + user name + API token from the hub's Token page |
| Jupyter server | Any Jupyter server: RunPod, Paperspace, Lambda, Vast.ai, SageMaker, your own GPU box. | URL + token |

Consumer Colab has no API for running code from another app, which is why the Colab route uses a tunnel.
- **Colab:** this is allowed only with paid compute units (Colab Pro or Pay As You Go). Free Colab runtimes prohibit remote connections.
- **All tunnel runtimes:** the URL changes whenever the runtime restarts. Edit the runtime with the new URL and token.

When a runtime is added, QuanTerm first tests the URL and token, then saves the token encrypted with Fernet:
- the key is `QUANTERM_SECRET_KEY`, or a key file (`artifacts/.secret-key`, or the `notebook-secrets` volume in Docker);
- the token is never returned to the browser.

Connecting starts a kernel and reports the runtime's Python version, CPUs, memory and GPU.

## Working with data

- **On this computer,** `quanterm` is importable: `from quanterm.notebook.data import history, fundamentals, models`.
- **Training sets:** **Send training set** builds the ML lab's current features and labels (the same code path as Train in QuanTerm) and writes them to the runtime's file system under `quanterm_data/<name>/`:
  - `data.csv`: features, `label`, `close`;
  - `meta.json`: features, label, task, threshold, validation and pipeline.

  It also writes `quanterm_kit.py` next to them. Data goes up through the runtime's file API, so a remote runtime never needs to reach QuanTerm. A training cell is added to the notebook.
- **On any runtime,** `quanterm_kit` (pandas and numpy only) has:
  - `load(name)` → `X, y, meta`;
  - `cross_validate(model, X, y, meta)`, the same purged walk-forward or k-fold splits as QuanTerm;
  - `save_model(model, meta, oos=…, folds=…)`;
  - `environment()`.

## Importing models

**Import model** reads `model.joblib` and `model.json` from the training set's folder and checks:
- the model follows the scikit-learn API (`predict`, plus `predict_proba` for classification);
- its input count matches the features;
- its scikit-learn version matches QuanTerm's major.minor version;
- its out-of-sample scores line up with the training set's dates.

QuanTerm then evaluates those scores against its own labels and prices: signal diagnostics, calibration and confusion. It registers the model as type `external`, so **Score latest bar** and **Backtest as strategy** work as usual.

Things to know:
- XGBoost, LightGBM and CatBoost estimators import if that package is also installed on the QuanTerm server.
- A PyTorch network needs a scikit-learn-style wrapper.
- Importing loads a pickled file, so only import from runtimes you control.

## Notebooks

- **Storage:** notebooks are saved in QuanTerm's database, sources and outputs both. The editor auto-saves.
- **Running:** **Run all** runs code cells in order and stops at the first error. Shift+Enter runs a cell and moves on; Ctrl/⌘+Enter runs it in place.
- **Outputs:** text, errors, tables (HTML in a sandboxed frame with scripts disabled) and images.
- **Files:** **Import .ipynb** and **Download .ipynb** use nbformat 4.

## API

| Method | Route | |
|---|---|---|
| GET | `/v1/notebooks/catalog` | providers, setup cell, local availability |
| GET, POST | `/v1/notebooks/runtimes` | list (never tokens); add after testing the connection |
| PATCH, DELETE | `/v1/notebooks/runtimes/<id>` | new URL/token/name; remove |
| POST | `/v1/notebooks/runtimes/<id\|local>/connect`, `disconnect`, `interrupt`, `restart` | kernel control |
| POST | `/v1/notebooks/runtimes/<id\|local>/training-set` | ML request + `set` → background task |
| POST | `/v1/notebooks/runtimes/<id\|local>/import-model` | `{set}` → background task with `model_id` |
| GET | `/v1/notebooks/runtimes/<id\|local>/files?path=quanterm_data` | training sets on the runtime |
| GET, POST | `/v1/notebooks` | list; create (optionally from `ipynb`) |
| GET, PUT, DELETE | `/v1/notebooks/<id>` | read; save (`name`, `runtime_id`, `cells` sources, `clear_outputs`); delete |
| GET | `/v1/notebooks/<id>/ipynb` | download |
| POST | `/v1/notebooks/<id>/run` | `{cells: [{id, source}]}` → background task, polled at `/v1/notebooks/tasks/<id>` |
