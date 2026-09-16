# Risk calculators and strategy books

The core packages have no Flask or frontend dependency. Risk outputs are research estimates; calling a calculator does not place orders or change a backtest allocation.

```python
from quanterm.risk import (
    binary_kelly, historical_tail_risk, stop_position_size,
    volatility_target, portfolio_risk, minimum_variance_weights,
)

historical_tail_risk([-0.10, -0.04, 0.02, 0.03], confidence=0.625)
stop_position_size(10000, entry_price=100, stop_price=95, risk_fraction=0.01)
volatility_target(observed_volatility=0.20, target_volatility=0.10)
minimum_variance_weights([[0.04, 0], [0, 0.01]])  # weights [0.2, 0.8]
```

Historical VaR is the empirical inverse-CDF quantile of negative simple returns. Expected shortfall averages the worst `1-confidence` mass, with fractional boundary observations. Values use the input return horizon, can be negative for profitable samples, and do not predict worst possible loss. Stop sizing assumes a fill at the specified stop; gaps and costs can exceed that planned loss. Volatility inputs must share annualization. Portfolio covariance must share a horizon across assets. The minimum-variance optimizer is fully invested and unconstrained, permits shorts/leverage, and rejects singular/ill-conditioned matrices. Its output is not automatically executable in the long-only backtester.

Flask and the Next proxy expose POST `/v1/risk/kelly`, `/v1/risk/tail-risk`, `/v1/risk/position-size`, `/v1/risk/volatility-target`, `/v1/risk/portfolio`, and `/v1/risk/minimum-variance`. JSON keys match the Python function arguments. No risk calculator page is reinstated.

## Strategies

`buy_and_hold`, `moving_average`, `donchian`, `bollinger`, and `rsi` are available through `ResearchConfig`, the CLI, and Strategy lab. The UI's **Strategy guide** has individual documentation pages. Signal calculations are deterministic, use completed bars, and execute no earlier than the next supplied open. RSI uses rolling simple gains/losses rather than Wilder smoothing. Donchian and Bollinger reference prior windows excluding the current close. Bollinger uses population standard deviation.

```sh
.venv/bin/python -m quanterm.cli.backtest --input prices.csv --symbol AMZN \
  --strategy donchian --lookback 20 --output report.json
```

Bollinger also accepts `--bollinger-entry 2 --bollinger-exit 0`; RSI accepts `--rsi-entry 30 --rsi-exit 70`. All three new strategies use `--lookback` (research default 20). Existing fast/slow windows remain report feature settings and must satisfy `0 < fast < slow`.

Completed API runs persist their portfolio and simulated execution books in **Books & reports**. The strategies are single-stock and long-only; they do not implement pairs trading or short-selling. They are conventional research baselines, not claimed reproductions of a particular author's book examples.

Historical and live OHLCV previews use Highcharts Stock candlesticks and a volume pane, with a navigator and range selectors. Candles display supplied bars without implicit grouping. Raw quote ticks remain tick records: an individual quote has no OHLCV candle until a separate aggregation interval and volume semantics are defined.
