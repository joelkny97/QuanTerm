# Phase 8 — Hardening, evaluation & rollout

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and verification. The plan text is kept for review history.

**Goal:** make AutoQuant trustworthy and safe to leave running: an evaluation harness for the
workflow itself, cost/limit tuning, security review, and a feature-flagged rollout.

## Scope

**In:** workflow eval harness, cost/budget tuning, security hardening, docs, staged rollout.
**Out:** new research capabilities (those are Phases 4–6).

## Reuse

- `quanterm/llm/agent/eval.py` + `fixtures.py` — the assistant already has an eval harness and
  fixtures; extend the same pattern to score AutoQuant runs (did gates fire correctly? did the
  solver stay in bounds? was context always filtered?).
- Langfuse — cost, latency and token dashboards per run and per stage.
- `quanterm/notebook/secrets.py`, existing auth (`quanterm/auth/`) — secrets and access control.
- The project's security review tooling (`/security-review`).

## Add

```
tests/autoquant/           # gate-firing, guardrail (no-raw-context), solver-bounds, reproducibility
docs/autoquant/runbook.md  # operating guide: start/stop, budgets, reading traces, failure triage
```

### Evaluation harness

Golden-case runs with known-good/known-bad data so regressions are caught:
- a known mean-reverting series → stat gate passes, robust strategy found;
- a random walk → stat/backtest gates reject, no signal emitted;
- an overfit candidate → deflated-Sharpe/multiple-testing gate rejects;
- an over-budget context → guardrail raises, run fails closed.
Score correctness of gate decisions, not just end output.

### Cost & limit tuning

- Calibrate `RunLimits` (model/tool/token/time) and `max_context_tokens` against real traces.
- Set per-day run and spend caps; verify alerting + halt on breach (Phase 7).
- Confirm heavy work is on queues, not kernels; tune worker concurrency.

### Security hardening

- Sandbox isolation review: per-run workdir, no cross-run artifact access, remote-runtime data
  minimization (only training-set files leave the box).
- Secrets never in context or logs; tokens stay Fernet-encrypted.
- Tool allowlists audited; no model path can reach an un-allowlisted tool or raw data.
- Run `/security-review` on the AutoQuant diff before enabling by default.

### Rollout

1. **Shadow:** AutoQuant runs produce reports only; no signals registered. Compare against manual research.
2. **Paper:** signals register as paper; monitor `LiveSignals` evaluation.
3. **Default-on behind a flag:** enable the service and n8n schedules; promotion stays human-gated.
Each stage is a feature flag in `AutoQuantConfig`; rollback is flipping the flag.

## Guardrails touchpoints

- The eval harness **tests the guardrails themselves** (no-raw-context, solver-bounds, paper-only)
  as first-class cases — guardrails that aren't tested don't count.
- Rollout is reversible at every stage; nothing is default-on until Phase 8 passes.

## Acceptance criteria

- Eval suite is green and runs in CI; a deliberately broken gate turns it red.
- Trace dashboards show per-run cost within budget; a breach alerts and halts.
- `/security-review` on the AutoQuant diff is clean.
- The runbook lets someone other than the author start, observe and stop the service.

## Open questions for review

- **agno vs plain typed agents** — adopt agno, or keep agents as plain Python behind the same
  interface? (Isolated to `agents.py` either way.)
- **n8n hosting** — add an n8n container to compose, or use an existing n8n instance? (Fallback is
  beat + API, no new container.)
- **Universe defaults** — which universes/themes do nightly sweeps cover first?
- **Model** — which model backs the LLM nodes (local Ollama for cost vs a hosted model for quality)?
- **Artifact retention** — how long to keep run artifacts for audit vs disk cost?

## As built

- **Evaluation harness:** `quanterm/autoquant/evals.py`, run with `python -m quanterm.autoquant.evals`; it exits non-zero on failure and is covered by tests. Six golden cases score *gate decisions*, not just final output. Current result: **6/6**.
  - mean reversion → passed
  - random walk → rejected
  - bad data → rejected at `qc_gate`
  - raw data in a model request → blocked before any model call
  - an out-of-bounds solver spec → rejected
  - skipping the promotion ladder → refused
- **Tests:** `tests/test_autoquant_service.py` (harness), `tests/test_autoquant_sandbox.py` (artifacts, broker, guard, sandboxes) and `tests/test_autoquant_pipeline.py` (Phases 3–8). That is **82 AutoQuant tests**. The full suite is **671 passed**; the only 2 failures are date-sensitive tests unrelated to AutoQuant, and they fail identically on a clean checkout.
- **Measured gate behaviour:** a 20-seed robustness sweep (Phase 6, "Measured behaviour").
- **Real-model failure path:** checked end to end against an unreachable Ollama endpoint.
- **Runbook:** [`runbook.md`](runbook.md) covers starting, observing, budgets, failure triage and the rollout switches.
- **Rollout switches:** environment variables, so no flag lives in code.
  - `QUANTERM_AUTOQUANT_MODE` (`shadow` → `paper`)
  - `QUANTERM_AUTOQUANT_DAILY_RUNS`
  - `QUANTERM_AUTOQUANT_SWEEP_EVERY`
  - `QUANTERM_AUTOQUANT_WEBHOOK_URL` / `_SECRET`
  - per-run `config.model` (`auto` | `off`)

### Security review (self-review of the AutoQuant diff)

| Area | Status |
|---|---|
| **Ownership** | Runs, candidates, sweeps, approvals, quota and notebook runtimes are all scoped by `owner()`. Sweeps run as their owner. A cancel key is server-generated and can't be supplied by a client |
| **Data reaching models** | Only through `ContextBroker` → `GuardedLLMProvider`: no frames, arrays, bytes, handles or non-finite numbers, and nothing over budget |
| **Model authority** | Choices from allowlists only, validated in code; no model-written code is ever executed. The solver takes declarative specs inside hard bounds. Explainer prose with an unsupported number is discarded |
| **Artifacts** | Write-once and checksummed. Names can't traverse paths; a hex `run_id` is required and other runs' handles are refused. Formats are non-executable (parquet, `.npy` without pickle, JSON) |
| **Sandbox** | Per-run folder plus a guaranteed kernel shutdown. This is *not* a security boundary: kernel code has the Jupyter server's OS permissions. Use the `notebook` container or remote runtimes for isolation |
| **Webhook** | http(s) only, 5-second timeout, redacted payload, optional HMAC. The URL is operator-set through the environment, not by users |
| **Spend** | Per-run model and tool budgets, a per-user daily run cap and one-at-a-time workers |

**Residual risks to accept or address:**
1. Any holder of a session token can promote that user's candidates (`confirm: true` is a policy check, not a second factor).
2. `QUANTERM_AUTOQUANT_WEBHOOK_URL` can point anywhere the server can reach. Treat it as an operator-only setting.
3. The repository's `/security-review` command was not run. It is a user-invoked review of the whole branch, which also contains unrelated work. Run it before setting `QUANTERM_AUTOQUANT_MODE=paper` in a shared deployment.

### Deviations

- **No `tests/autoquant/` folder.** Tests sit at the top level like the rest of the repository's tests.
- **No staged rollout code.** The three stages (shadow → paper → default-on schedules) are the environment switches above, which the runbook walks through.
