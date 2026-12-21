# Phase 6 — Hypothesis, backtest-check gates & solver-based optimization

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and verification. The plan text is kept for review history.

**Goal:** turn screened features into a **tested strategy hypothesis**, run the backtest-check
gates, and perform **optimization via a solver the workflow generates** — all before any signal
is emitted.

## Scope

**In:** hypothesis → strategy definition; backtest-check gate; the solver spec + validated
execution; the optimized, gated candidate. **Out:** registering/promoting the signal (Phase 7).

## Reuse

- `quanterm/strategies/builder.py` + `pipeline.py` + `model.py` — a hypothesis becomes a
  **validated strategy definition** (block pipeline, combined strategy, or ML model), reusing the
  exact types the rules builder and backtester already run.
- `quanterm/backtest/` + `quanterm/strategies/batch.py` (`causal_batch`) — backtest with causality
  enforcement, next-open fills and costs already built in.
- `quanterm/research/` research-backtest job (`RESEARCH` `JobKind`) — long backtests run as jobs.
- `quanterm/ml/validation.py` — OOS / walk-forward / cross-validation primitives.
- `quanterm/risk/` — `minimum_variance_weights`, `portfolio_risk`, `volatility_target`,
  `binary_kelly` are the **optimization/sizing primitives the solver targets**.

## Add

```
quanterm/autoquant/
  hypothesis.py   # Hypothesis -> StrategyDefinition (validated via StrategyBuilder/blocks.validate)
  checks.py       # BacktestGate: OOS/walk-forward, deflated Sharpe, turnover/capacity, cost
                  #   sensitivity, regime split, multiple-testing correction (uses Phase 5 trial count)
  solver.py       # SolverSpec (typed) + a validated, bounded solver runner
```

### The workflow-generated solver (key requirement)

The `solver_author` agno agent (Phase 3) emits a **declarative `SolverSpec`**, never executable
code:
- `objective` (from an allowlisted set: Sharpe, Sortino, min-variance, return-at-target-vol, …)
- `variables` + bounds (e.g. block windows, entry/exit thresholds, weights)
- `constraints` (gross/net exposure, max weight, turnover, drawdown cap)
- `method` (grid / Bayesian / convex via the risk primitives / `scipy.optimize`)

`solver.py` **validates the spec against a schema and bounds, then runs it deterministically** in
the sandbox/as a job, calling the existing risk primitives for closed-form cases and `scipy` for
the rest. The agent proposes the *search*; code performs the *math*. Objectives/constraints
outside the allowlist are rejected.

### Backtest-check gate (must pass before signal generation)

- in-sample vs out-of-sample / walk-forward consistency,
- deflated Sharpe & multiple-testing correction using Phase 5's recorded trial count,
- turnover, capacity and transaction-cost sensitivity,
- regime split (e.g. the dealer-gamma regime from the options work),
- stability across parameter neighborhoods (no knife-edge optima).

A fail ends the run with a report or loops back to revise the hypothesis (bounded retries in
`RunLimits`).

## Guardrails touchpoints

- **No model-written code or numbers.** The solver is a validated spec run in code; backtests and
  stats are deterministic. The model only proposes choices from allowlisted sets.
- **Overfitting defense is a gate, not advice** — deflated Sharpe + multiple-testing correction
  are mandatory before Phase 7.
- **Jobs, not kernels,** for heavy optimization/backtest sweeps (reuse the `ml`/`autoquant` queues).
- **Reuse, not rebuild:** optimization leans on existing `quanterm/risk` primitives; `scipy` fills
  gaps only where no primitive exists.

## Acceptance criteria

- A hypothesis compiles to a strategy definition that the existing backtester runs unchanged.
- An invalid `SolverSpec` (unknown objective, out-of-bounds variable) is rejected before running.
- A grid and a `scipy` optimization return the same optimum on a convex test objective.
- The backtest gate fails an overfit, high-turnover strategy and passes a robust one.

## Risks / notes

- Optimization is where overfitting enters — prefer coarse, bounded search and robustness checks
  over squeezing the last basis point.
- Keep solver runtime bounded; a runaway search is killed by the Celery hard limit and recorded.

## As built

| File | Role |
|---|---|
| `quanterm/autoquant/hypothesis.py` | One transparent template (a rolling z-score of the feature, entry/exit thresholds). The IC's sign picks contrarian or trend. It compiles to a standard `pipeline` strategy through `StrategyBuilder` |
| `quanterm/autoquant/solver.py` | `SolverSpec`, `validate_spec` (objective, method and weighting allowlists; hard variable bounds; budget ≤ `max_evaluations`), `solve` (grid / seeded random / bounded Powell with a hard evaluation stop), `weights` (via `quanterm.risk.minimum_variance_weights`, with an inverse-volatility fallback) and the `optimize` stage, which searches **in-sample only** |
| `quanterm/autoquant/backtests.py` | Thin helpers over `research_backtest`. Every fill, cost and causality check comes from the reference engine (about 40 ms per backtest) |
| `quanterm/autoquant/checks.py` | `backtest_gate` with five criteria, plus `deflated_sharpe` |

### Deviations

- **Optimize runs before the backtest gate.** The gate then judges the *tuned* candidate on data the solver never saw, and the solver's evaluations count as trials. That is strictly safer than the original order.
- **The deflated Sharpe uses the null variance (1/T).** It does not use the dispersion of the trial Sharpes, and still counts every trial as independent. Grid trials are correlated neighbours on one signal, so their dispersion reflects real differences, not luck. The first version used that dispersion and rejected even very strong synthetic signals (my error, caught by the robustness sweep below).
- **Default history is 5 years** (`history_days: 1825`). On 3 years, a 34-trial search leaves too little evidence: a Sharpe of 1.9 sits only about 0.5 standard errors above the luckiest of 34 noise trials.

### Measured behaviour (synthetic markets, default config, model off)

| Market | Seeds | Verdict |
|---|---|---|
| Random walk | 20 | **0 false passes** (all rejected, mostly at the feature gate) |
| Mean reversion, φ = 0.90 | 8 | 3 pass |
| Mean reversion, φ = 0.85 | 8 | 5 pass |
| Mean reversion, φ = 0.75 | 8 | 6 pass |
| Random walk with a third of sessions missing and impossible jumps | 1 | rejected at QC |

Every mean-reversion rejection was the deflated-Sharpe check, never another stage. The gate trades power for specificity, as intended. If real-world use rejects too much, lower `gate_min_dsr` per run, not globally, and record why.
