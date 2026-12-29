# Phase 5 — Feature & metric extraction across universes

> **Status: implemented.** See [As built](#as-built) at the end for what shipped, where it
> deviates from the plan below, and verification. The plan text is kept for review history.

**Goal:** automate **feature extraction and metric calculation** for signal exploration across the
commonly-used quant universes — technical, fundamental and social — reusing the research block
system so everything stays causal, point-in-time and backtest-compatible.

## Scope

**In:** a feature catalog, a feature-build stage that computes feature sets as artifacts, and a
metric library of common factors. **Out:** turning features into a strategy/signal (Phase 6).

## Reuse (this phase is almost entirely reuse)

- `quanterm/research/blocks.py` — the block library already covers the universes:
  - **Technical:** `returns`, `momentum`, `sma/ema`, `zscore`, `rsi`, `pctb`, `volatility`,
    `rank`, cross-asset `ratio/spread/corr/beta`, `external`.
  - **Fundamental:** `fundamental` block over `FUNDAMENTAL_METRICS` (PE, PS, PB, margins, ROE,
    growth, FCF yield, …), point-in-time from filings.
  - **Options:** `options_metric` over `OPTION_METRICS` (IV, skew, put/call, dealer gamma, flip, …).
  - **Social/news:** `news_metric` over `NEWS_METRICS` (mentions, sentiment, bullish share, buzz).
  - **Events:** `days_since_event`, `event_window`.
- `quanterm/research/company.py` — point-in-time company data loading for the above.
- `quanterm/ml/train.py` `feature_frame` + `quanterm/ml/registry.py` — feature sets persist and
  version exactly like ML training sets; no new persistence.
- `quanterm/notebook/data.py` — sandbox access to the same data path.

## Add

```
quanterm/autoquant/
  features.py     # FeatureCatalog: named feature specs = block pipelines; build(universe, specs) -> artifact
  metrics.py      # common factor/metric library expressed as block pipelines (momentum, value,
                  #   quality, low-vol, carry, sentiment, gamma-regime, …) — presets, not new engines
  selection.py    # deterministic feature screening (coverage, variance, IC, redundancy/corr pruning)
```

### Feature catalog

A feature spec is **just a validated block pipeline** (reuse `blocks.validate`). The
`feature_scout` agno agent proposes *which* presets/combinations to try (names only); `features.py`
computes them deterministically into a feature matrix artifact. Because features are block
pipelines, any feature the workflow invents is immediately usable in the rules builder, ML lab and
backtester — no translation layer.

### Metric library (presets across universes)

Ship a curated set of common quant factors as block-pipeline presets so the workflow has a
vetted starting palette:
- **Technical:** trend/momentum, mean-reversion z-scores, realized-vol, breakout.
- **Fundamental:** value (earnings/FCF yield), quality (ROE, margins), growth, leverage.
- **Options:** IV-RV spread, skew, dealer gamma regime (`dealer_gamma_norm`, `spot_vs_flip`).
- **Social:** sentiment, buzz, mention momentum.

### Feature screening (deterministic)

Before a feature set proceeds: coverage/NaN screen, near-zero-variance drop, information
coefficient vs forward returns, and correlation/redundancy pruning. All numeric, all recorded.

## Guardrails touchpoints

- **Zero new feature engines.** Features are compositions of existing blocks; the metric library
  is presets, not new code paths. This directly satisfies "don't change too many feature builds."
- **Handle-based:** feature matrices are artifacts; the model sees the catalog (names + IC + stats),
  never the matrix.
- **Causality inherited:** block pipelines are already causal and point-in-time, so features can't
  leak the future.

## Acceptance criteria

- `FeatureCatalog.build` produces a versioned feature-matrix artifact from a universe + specs,
  reproducible from its recorded spec.
- Screening drops a constant feature and a duplicate of an existing one; keeps an independent one.
- A built feature set loads unchanged into the ML lab / rules builder (round-trip test).

## Risks / notes

- Guard against feature mining / multiple-testing inflation — record how many features were tried
  so Phase 6 can apply the right significance correction.
- Social/options history is short (capture-based); the catalog must mark feature availability
  windows so Phase 6 backtests don't overclaim.

## As built

| File | Role |
|---|---|
| `quanterm/autoquant/metrics.py` | 19 presets across the universes: technical (7), fundamental (5), options (4: IV−RV, skew, dealer gamma tilt, spot vs flip), social (3). Each is validated as a block pipeline at import time, which caught a block id colliding with the `high` price field |
| `quanterm/autoquant/features.py` | `feature_build` (a **gate**) plus the screening logic, which lives here rather than in a separate `selection.py` |

**Screening.** Uses the in-sample window only:
- coverage of at least 80%
- not constant
- Spearman IC against the forward return, with a t-statistic on the *effective* sample (observations ÷ horizon, because forward returns overlap)
- greedy redundancy pruning at |corr| > 0.9

A test builds a feature that is perfect *only out of sample* and checks that it is not selected.

**Default universe is `technical` only.** It needs only prices, so runs work offline and on any symbol. Turn on `fundamental`, `options` or `social` per run. Their company data loads point in time through `quanterm.research.company.company_frame`; if a source has no history yet (options and news build history from daily captures), the feature is marked unavailable rather than failing the run.

**Multiple testing.** `tried` (features evaluated) feeds the backtest gate's trial count.

### Deviation

Feature screening is a **gate** (run status `rejected`), not a work stage. "No feature carried signal" is a research verdict, not a failure to do the work.
