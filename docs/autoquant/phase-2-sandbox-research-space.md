# Phase 2 — Sandbox / research space & the context broker

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and what carries forward. The plan text is kept for review history.

**Goal:** give each AutoQuant run an **isolated research space** for long-running computation and
exploratory work, and build the **context broker** that keeps large data away from models. This
phase makes "data by handle, never by value" real.

## Scope

**In:** per-run sandbox provisioning on the existing Jupyter service; artifact store (data by
handle); the context broker + filtering rules; a safe code-exec path for workflow-authored cells.
**Out:** deciding *what* to compute (Phases 4–6). Here we only provide the space and the guardrail.

## Reuse

- `quanterm/notebook/service.py` + `jupyter.py` (`JupyterClient`) — start a kernel, put/get
  files, execute cells, interrupt/shutdown. This is already the app's Jupyter integration.
- Compose `notebook` service (2 CPU / 4 GB, token auth) + `notebook-work` volume — the default
  local research space. Remote GPU runtimes (`colab`/`jupyter`/`jupyterhub`) are already
  supported for heavy jobs and are reused unchanged.
- `quanterm/notebook/secrets.py` (Fernet, `QUANTERM_SECRET_KEY`) — runtime tokens stay encrypted.
- `quanterm/notebook/data.py` — in-kernel `from quanterm.notebook.data import history, fundamentals, models`
  so sandbox code pulls data through the vetted path, not ad-hoc network calls.

## Add

```
quanterm/autoquant/
  sandbox.py      # SandboxManager: acquire(run_id) -> Sandbox (kernel + workdir under notebook-work/<run_id>/)
  artifacts.py    # ArtifactStore: put(df|obj) -> handle; stat(handle); sample(handle, n); open(handle)
  context.py      # ContextBroker: build(stage_output, budget) -> filtered, token-bounded context
```

### Sandbox model

- **Short/interactive stages** run cells on the local `notebook` kernel (cap enforced by
  `QUANTERM_NOTEBOOK_LOCAL_TIMEOUT`).
- **Long/heavy stages** (big feature builds, training) run as **Celery jobs on the `ml`/`autoquant`
  queue**, writing results to the artifact store — not as blocking cells. The sandbox is for
  exploration and glue; durable compute is a job. This keeps "constantly available for long
  computations" true without tying up a kernel.
- Each run gets `notebook-work/autoquant/<run_id>/` as its root; teardown shuts the kernel and
  optionally retains artifacts for audit.

### Artifact store (the handle layer)

Every dataset/frame/model is written to the run's workdir and referenced by a handle:
`{id, kind, path, schema, shape, created_at, checksum}`. Agents and the API pass **handles**.
`stat(handle)` and `sample(handle, n)` produce the only data that may ever reach a model.

### Context broker (enforces the filtering rules)

`ContextBroker.build(stage_output, budget)` returns a context that:
1. Replaces any frame/array with `{handle, schema, shape, stats, sample}`.
2. Summarizes/truncates text to the `max_context_tokens` budget and records drops.
3. Routes long reference material through `quanterm/llm/vectors.py` retrieval; passes only top-k.
4. Emits a typed, template-shaped context — never a free-form concatenation.
This is called by the guardrail host before **every** `LLMRequest` in Phase 3+.

## Guardrails touchpoints

- **Context-filtering rules are implemented here**, not just documented. Add a hard assertion:
  an `LLMRequest` whose context contains a raw array/frame, or exceeds the token budget, raises
  before any network call. Fail closed.
- **Sandbox isolation:** per-run workdir, no access to other runs' artifacts; remote runtimes
  never receive QuanTerm internals beyond the training-set file path (existing design).
- **No new secrets path:** reuse `secrets.py`.

## Acceptance criteria

- A run acquires a sandbox, writes a sample frame as an artifact, and reads back only
  `stat`/`sample` — the full frame never leaves the store.
- `ContextBroker.build` rejects an over-budget or raw-data context in tests.
- A long compute dispatched as a job writes its artifact and the sandbox kernel stays free.
- Teardown releases the kernel; artifacts are retained under the run id.

## Risks / notes

- The local `notebook` kernel is single-tenant and CPU-capped; concurrent runs must queue heavy
  work to Celery, not fight over the kernel. Document the concurrency limit.
- Retaining artifacts has a disk cost — add a prune policy (reuse the `prune_jobs` beat pattern).

## As built

### What shipped

| File | Role |
|---|---|
| `quanterm/autoquant/artifacts.py` | `ArtifactStore` (write-once, run-scoped, checksummed) and `ArtifactHandle` (schema, shape, stats, checksum); `prune` |
| `quanterm/autoquant/context.py` | `ContextBroker` (filtering + budget, fail closed), `assert_safe`, `check_request`, and `GuardedLLMProvider` (the model choke point) |
| `quanterm/autoquant/sandbox.py` | `Sandbox` (one kernel in the run's folder; `execute`/`push`/`pull`/`close`) and `SandboxManager` (runtime resolution, per-runtime capacity, guaranteed teardown) |
| `tests/test_autoquant_sandbox.py` | 27 tests, including a real local-Jupyter round trip and the guard inside `WorkflowAgentService` |

Changes to existing code, all pure additions:
- `NotebookService.client_for(key)`: a public accessor for a runtime the current user owns. It reuses the existing owner check and token decryption.
- A `quanterm.prune_autoquant` daily beat task, routed to the `autoquant` queue because only that worker mounts the artifacts.
- An `autoquant-artifacts` volume on `worker-autoquant` in `compose.yaml`.

Orchestrator changes:
- Each run gets a `run_id`, an `ArtifactStore` and a lazily opened sandbox on its `StageContext`.
- The run record (now **version 2**) carries the `run_id`, artifact *metadata* only, and sandbox usage.
- A run whose stages never ask for a sandbox never contacts Jupyter and never creates an artifact folder.

### How the guardrails are enforced

- **Data by handle.** Stages put values into `context.artifacts`. The record and any model context only ever see `handle.summary()`: schema, shape and summary statistics, plus up to 5 evenly spaced sample rows when built through the broker.
- **Single choke point.** Wrapping a provider in `GuardedLLMProvider` means every `runtime.complete` inside `WorkflowAgentService` is checked first. A context containing a DataFrame, Series, array, bytes, an artifact handle, a non-finite number, any non-JSON value, or more tokens than the budget raises `ContextError` and the model is never called. This is tested through the real host.
- **Reductions before refusal.** When a context is over budget, the broker applies reductions in a fixed order:
  1. remove samples
  2. trim artifact statistics to fewer columns
  3. shorten strings
  4. shorten lists
  5. drop retrieved references

  Each step is recorded in `dropped`. If the context still doesn't fit, it raises rather than sending the overflow.
- **Tamper evidence.** Every artifact read verifies its SHA-256. Artifact names can't escape the run folder, and a handle from another run is refused.

### Deviations from the plan

- **Long computation runs in the sandbox, not as Celery sub-jobs yet.** The run's kernel has its own cell timeout (`sandbox_cell_timeout`, default 30 minutes), and `config.runtime` can point the run at a remote GPU runtime the user has saved. Dispatching sub-jobs onto the `ml` queue is deferred to Phases 4–5, when there is real compute to dispatch. One constraint applies then: a stage must never wait on a sub-job in the `autoquant` queue, because that worker runs one job at a time and would deadlock.
- **Retrieval is injected, not wired.** `ContextBroker(retriever=...)` takes any `(query, k) -> [{'text', 'source'}]` callable. Connecting it to `quanterm/llm/vectors.py` needs an embedder, so it belongs to Phase 3 alongside the model.
- **Token counts are estimated** at about 4 characters per token (conservative; the repo has no tokenizer). Pass `counter=` to use a model's real tokenizer.
- **Remote sandbox files are not deleted.** `JupyterClient` has no delete call, and adding one would be a core change. The kernel is always shut down; folders on the runtime are scratch space. The worker-side artifact store is the durable record and is pruned daily (`QUANTERM_AUTOQUANT_KEEP_DAYS`, default 30).
- **Isolation is organisational.** Each run's kernel starts in `autoquant/<run_id>/`, inside the user's own folder on the shared local server. Kernel code can still read anything the Jupyter server's OS user can. Real isolation comes from the runtime itself (the 2-CPU, 4 GB `notebook` container, or a remote machine).

### Using it from a stage

```python
def data_pull(context):
    handle = context.artifacts.put(frame, 'prices')                 # value written once, referenced by handle
    built = context.broker().build({'prices': handle}, reserve_tokens=200)   # summary + sample, within budget
    sandbox = context.sandbox()                                     # opened on first use, shut down at run end
    sandbox.push(handle)                                            # → prices.parquet in the run's folder
    sandbox.execute("import pandas as pd; f = pd.read_parquet('prices.parquet'); f.diff().to_parquet('d.parquet')", check=True)
    derived = sandbox.pull('d.parquet', 'prices-diff')              # validated, checksummed new artifact
    return StageOutcome('passed', 'pulled prices', output={'prices': handle.id}, artifacts=(handle.id, derived.id))
```

### Carried forward

- **Phase 3** hands `GuardedLLMProvider(real_model, max_context_tokens=config.max_context_tokens)` to `WorkflowAgentService`, builds every context through `context.broker()`, wires the retriever to the vector index, and adds cooperative cancellation between stages.
- **Phases 4–5** decide which work runs in the sandbox and which runs as `ml`-queue sub-jobs, subject to the deadlock constraint above.
