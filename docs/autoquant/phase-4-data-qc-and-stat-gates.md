# Phase 4 — Data QC, cleansing & statistical-test gates

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and verification. The plan text is kept for review history.

**Goal:** implement the **hard gates** that must pass before any feature or signal work — data
quality/cleansing and statistical validity. This is the backbone's last load-bearing piece and
should ship before trusting any agent output.

## Scope

**In:** data-pull stage; a deterministic QC + cleansing gate; a statistical-test gate; typed gate
reports. **Out:** feature content (Phase 5), backtest checks (Phase 6). These gates run on the
input data/universe, not on strategies.

## Reuse

- `quanterm/feeds/` + `quanterm/datasources/` — data pull (history, fundamentals, options, news,
  macro). Already cached and point-in-time.
- `quanterm/universe/` — expand a universe spec (index/sector/industry/SIC/watchlist) into symbols.
- `quanterm/risk/calculators.py` — `historical_tail_risk` and friends already validate return
  inputs (finite, ≥ -1); reuse their input-validation style and some diagnostics.
- `quanterm/research/` causal/point-in-time machinery — any cleansing must preserve causality.
- Existing stats deps: `statsmodels`, `scipy`, `numpy`, `pandas` (in the `research` extra).

## Add

```
quanterm/autoquant/
  qc.py           # DataQC: coverage, gaps, duplicates, outliers, corporate-action sanity, staleness
  cleansing.py    # deterministic, causal cleansing ops (fill/clip/winsorize) with a recorded recipe
  stats.py        # StatGate: stationarity (ADF/KPSS), autocorrelation (Ljung-Box), normality,
                  #           variance ratio, half-life (for mean-reversion), min-sample checks
  gates.py        # Gate protocol: run(input) -> GateReport{passed, metrics, reasons, artifacts}
```

### QC + cleansing gate

- **Checks:** missing-data ratio, date gaps vs trading calendar, duplicate/overlapping bars,
  extreme/outlier returns, split/dividend sanity, data staleness vs `as_of`, minimum history.
- **Cleansing is causal and recorded:** every operation (e.g. winsorize at p1/p99, forward-fill ≤
  n) is applied point-in-time and written to the run as a reproducible recipe. No look-ahead.
- **Fail criteria** are config-driven thresholds; a fail stops the run with a report.

### Statistical-test gate

Tailored to what's being researched (mean-reversion vs momentum vs factor):
- stationarity (ADF, KPSS), autocorrelation (Ljung-Box), variance ratio, mean-reversion half-life,
  normality (Jarque-Bera), heteroskedasticity, and sample-size adequacy for the horizon.
- The `stat_analyst` agno agent (Phase 3) only *interprets* these numbers into a rationale; the
  numbers come from `stats.py`.

## Guardrails touchpoints

- **Pure additions:** `quanterm/risk` and `quanterm/research` are *called*, not modified. If a
  shared helper is genuinely useful there, add it as a new function with a default — flagged in review.
- **Gate reports are handle-based:** full diagnostic frames go to the artifact store; only
  summary metrics + pass/fail reach the model.
- **Determinism:** fixed seeds, fixed thresholds from config; same input + `as_of` → same verdict.

## Acceptance criteria

- A clean synthetic series passes both gates; a series with injected gaps/outliers fails QC with
  specific reasons; a random-walk fails a mean-reversion stat gate.
- Cleansing recipe replays to an identical cleaned series (reproducibility test).
- No look-ahead: a cleansing op using future data is caught by a causality test.

## Risks / notes

- Don't over-cleanse — aggressive winsorizing can manufacture signal. Keep cleansing conservative
  and always recorded; the gate should prefer *rejecting* bad data over *rescuing* it.
- Thresholds are research-sensitive; expose them in `AutoQuantConfig` with documented defaults.

## As built

| File | Role |
|---|---|
| `quanterm/autoquant/data.py` | `data_pull`: point-in-time history through `quanterm.research.lab.default_fetch` and `frame_from_rows`; one artifact per symbol; the shared `split_point` |
| `quanterm/autoquant/qc.py` | `qc_gate`: `check` (coverage, missing, non-positive, extreme moves, staleness, duplicates) and `cleanse` (a causal, recorded recipe) |
| `quanterm/autoquant/stats.py` | `stat_gate`: the research lab's ADF/KPSS/Hurst/half-life/Ljung–Box, plus variance ratio and Jarque–Bera |

- **No snooping in the statistics.** Diagnostics run on the **in-sample window only**. An earlier draft computed style evidence on the full history, which would have leaked the held-out window into the hypothesis; I caught and fixed that before shipping.
- **Conservative cleansing.** Prices are never winsorized (that would manufacture signal). Forward-fill uses only the previous close, for at most `qc_max_ffill` sessions. A symbol that fails QC is excluded; the gate fails only when too few symbols survive.
- **Style evidence never gates.** It is informational and noisy on a single sample (a random walk can read as "momentum"); the backtest gate decides whether a signal exists.
- **Gate reports are the stage outcomes.** There is no separate `gates.py`: each gate's `StageOutcome.output` holds its measured values and reasons.
