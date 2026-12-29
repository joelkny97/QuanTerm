# Phase 7 — Signal generation, registration & always-on operation

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and verification. The plan text is kept for review history.

**Goal:** emit the validated candidate as a **registered signal (paper-first)**, and make
AutoQuant **continuously available** via an n8n control plane — the autonomous, always-on mode the
request asks for.

## Scope

**In:** signal generation/registration; promotion (human-in-the-loop) gate; n8n triggers/schedules/
notifications; continuous operation & scheduling. **Out:** live order execution (out of scope —
AutoQuant produces signals, not trades).

## Reuse

- `quanterm/live/signals.py` (`SignalStore`, `LiveSignals`) — generated signals register here and
  are evaluated by the existing `quanterm.evaluate_signals` beat task. **No new signal engine.**
- `quanterm/tasks/celery_app.py` beat schedule — add AutoQuant periodic triggers alongside
  `evaluate_signals`/`capture_options`.
- `quanterm/portfolio/`, `quanterm/ledger/` — generated signals feed paper books that already exist.
- Langfuse — per-run audit trail for every generated signal.
- `services/api/signals.py` — the API surface for listing/inspecting signals is reused.

## Add

```
quanterm/autoquant/
  generate.py     # Candidate -> SignalDefinition registered via SignalStore (status: paper/candidate)
  promote.py      # promotion gate: paper -> candidate -> (manual) live-eligible, with audit
services/autoquant/
  triggers.py     # trigger surface the control plane calls (API + beat entries)
docs/autoquant/
  n8n-workflows/  # exported n8n workflow JSON (reviewable, version-controlled)
```

### Signal generation & promotion

- A passing candidate becomes a `SignalDefinition` in `SignalStore` marked **paper** — it never
  goes live automatically (guardrail #4). `LiveSignals.run_due` evaluates it like any other.
- **Promotion is a LangGraph interrupt / human-in-the-loop gate:** paper → candidate →
  live-eligible requires explicit human approval, surfaced through the API and n8n, with the full
  run trace attached.

### n8n control plane (the "constantly available" layer)

n8n orchestrates *when/what*, calling the AutoQuant API or enqueuing jobs — it runs **no heavy
compute**:
- **Schedules:** nightly post-close research sweeps over a universe (fan-out, one run per name/theme).
- **Webhooks/events:** kick a run on a new filing, an options-capture, a news spike, or a manual ask.
- **Approval routing:** deliver promotion requests to a human (Slack/email/UI) and resume the
  interrupted graph on approval.
- **Notifications:** post run summaries + Langfuse links; alert on gate failures or budget breaches.

> **Fallback:** everything n8n does here is also expressible as Celery beat entries + API calls
> already in the repo. n8n is the ergonomic/visual layer; it is not load-bearing. Keep its
> workflows exported as JSON in `n8n-workflows/` so they're reviewable and reproducible.

### Continuous operation

The `autoquant` worker runs always-on; long computations are jobs on the `autoquant`/`ml` queues;
idle cost is near-zero because runs are triggered, not polled. Concurrency and per-day run budgets
are config-capped so an always-on service can't runaway-spend on models or compute.

## Guardrails touchpoints

- **Paper-first, human-gated promotion** — no autonomous path to live.
- **Budgets at the control plane too:** n8n/beat triggers respect a per-day run cap and the
  per-run `RunLimits`; a breach alerts and halts new runs.
- **Reuse:** signals, beat, portfolio and API are all existing; AutoQuant only registers and routes.

## Acceptance criteria

- A passing run registers a paper signal that `LiveSignals` evaluates on schedule.
- Promotion to live-eligible is impossible without a recorded human approval.
- An n8n schedule triggers a sweep; results and a Langfuse link arrive as notifications.
- Disabling n8n leaves a working beat-driven path (fallback test).

## Risks / notes

- Always-on + model calls = cost risk — the per-day budget cap and alerting are mandatory, not
  optional.
- Fan-out over a large universe can flood the queue; cap concurrency and stagger via the scheduler.

## As built

| File | Role |
|---|---|
| `quanterm/autoquant/generate.py` | `signal_gen`: the code-written explanation (the explainer agent may rephrase it, subject to the number check), the candidate record, and paper signals armed through the unchanged `LiveSignals.arm`. Each armed record is tagged with its run and candidate |
| `quanterm/autoquant/promote.py` | `CandidateStore` and the audited ladder `shadow → paper → candidate → live_eligible` (any status → `retired`, which pauses its signals) |
| `quanterm/autoquant/schedules.py` | Sweeps: saved requests on an interval, submitted *as their owner* by the `quanterm.autoquant_sweeps` beat task (every 15 minutes) |
| `quanterm/autoquant/notify.py` | Webhook: a redacted summary of every finished run, optionally HMAC-signed, best-effort |
| `quanterm/autoquant/control.py` | `submit_run`, the single submission path for the API and sweeps, plus the daily quota (`QUANTERM_AUTOQUANT_DAILY_RUNS`, default 25) and the mode cap |
| `services/autoquant/api.py` | Runs, cooperative cancel, candidates and promotion, sweeps CRUD and run-now, and a catalog that also shows today's quota |
| `docs/autoquant/n8n-workflows/` | Three importable templates (nightly sweep, run-finished review, human approval form) and their setup notes |

**Safety defaults:**
- `QUANTERM_AUTOQUANT_MODE` defaults to `shadow`. No run arms signals, whatever its config asks, until the deployment sets `paper`.
- Promotion needs `confirm: true` from the signed-in owner and moves one step at a time. `candidate` and `live_eligible` need a written justification of at least 20 characters.
- `live_eligible` is a review label. QuanTerm places no live orders.

**Paper signals.** These are QuanTerm's existing advisory signals: one armed strategy per weighted symbol, with its portfolio weight as `max_weight`, evaluated after each session by `quanterm.evaluate_signals`.

### Deviations

- **The quota has its own ledger.** The first version counted the shared `jobs` table. Tests showed it never triggered on the local backend, which writes no rows there.
- **n8n runs outside the compose stack.** The templates call the public API with a normal session token. Running n8n is optional, and sweeps plus the webhook cover the same ground without it.
- **Promotion is an API transition, not a graph interrupt** (see Phase 3).

**Verified:**
- a golden end-to-end run in shadow mode
- paper mode capped by the deployment
- paper mode arming tagged signals through a real `LiveSignals`
- every ladder refusal
- webhook signature and redaction
- sweep scheduling and failure recording
- the quota on the API (HTTP 429)
