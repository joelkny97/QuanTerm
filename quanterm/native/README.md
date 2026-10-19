# Numerical kernels

`quanterm.native` holds the vectorized NumPy kernels used by the research
blocks, the ML labels and the forecast lab:

- `rolling_rank`
- `event_positions`
- `path_max_drawdowns`
- `block_bootstrap_indices`

Each one dispatches to an optional compiled `quanterm.native._core` extension
when it is importable. Set `QUANTERM_DISABLE_NATIVE=1` to force NumPy.

## Phase 6e outcome: no C++ extension (yet)

We profiled first (Apple Silicon, Python 3.9, NumPy 2.0). The kernels already
run in milliseconds, and the slow path was algorithmic: pipeline, model and
custom strategies re-evaluated their whole history on every bar (O(n²)).
Fixing the algorithm removed it.

- **Batch evaluation.** `BaseStrategy.precompute` evaluates once over the whole feed. `strategies/batch.py:causal_batch` first re-runs the strategy on prefixes at four cut points and requires identical outputs. Any lookahead falls back to exact bar-by-bar replay, and the report records which path ran (`manifest.evaluation`). SDK strategies that override `fit()` always replay bar by bar.
- **Kernel swaps.** The `rank` block uses `rolling_rank` (9.1 ms → 1.2 ms at 5k bars), and event positions use `event_positions`. Tests check that both match the previous pandas implementation exactly.
- **Report building.** Reports use shallow dataclass records instead of `asdict` deep copies, and rolling volatility is vectorized. Both produce identical output.

Backtest time on synthetic daily bars. Returns and fills are identical before and after.

| Strategy kind | 1,500 bars before | 1,500 bars after | 5,000 bars after |
|---|---|---|---|
| pipeline, state mode (EMA/SMA/rank) | 2.66 s | 0.08 s | 0.24 s |
| pipeline, event mode | 2.14 s | 0.07 s | 0.25 s |
| custom SDK module | 1.44 s | 0.07 s | 0.24 s |
| built-in moving average | 0.12 s | 0.08 s | 0.25 s |

At 5,000 bars the engine loop itself (broker, book, runner) takes about 0.07 s.
The rest is data preparation and report serialization, which are Python and JSON
work, not numerics. A C++ module would not change these numbers, so
`CppCore/` stays unbuilt. Revisit if one of these appears:

- intraday backtests with hundreds of thousands of bars per run, or wide multi-instrument books (phase 7), where the per-bar engine loop dominates;
- large Monte Carlo runs (`paths × horizon` above about 10⁷).

If that happens, the plan in `docs/HANDOFF.md` still applies:

- header-only C++17 kernels in `CppCore/compute/`
- a pybind11 module in `CppCore/bindings/` that builds `quanterm.native._core`
- the NumPy fallback kept, with equality tests between the two backends

Keep the RNG-based bootstrap in NumPy, because a C++ RNG can't reproduce NumPy's streams.

Benchmark script: build synthetic rows and time `research_backtest` for each
strategy kind (see `tests/test_batch_evaluation.py` for the definitions).
