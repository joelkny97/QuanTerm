"""A reproducible first strategy workflow with plain JSON results."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from math import isfinite
from typing import Any, Callable, Dict, Iterable, Iterator, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quanterm.analytics import drawdown_series, rolling_volatility, simple_returns, sma
from quanterm.backtest import NextOpenBroker, run_backtest
from quanterm.core.market import Bar
from quanterm.feeds.adjustments import MODES as ADJUSTMENTS, accounting_plan, prepare_rows
from quanterm.feeds.research import BarFeed, DailyBarFeed
from quanterm.strategies import BuyAndHold, MovingAverageCross, build_strategy
from quanterm.strategies.catalog import definition_from_config


@dataclass(frozen=True)
class ResearchConfig:
    symbol: str
    strategy: str = "moving_average"
    fast: int = 20
    slow: int = 50
    lookback: int = 20
    bollinger_entry: float = 2.0
    bollinger_exit: float = 0.0
    rsi_entry: float = 30.0
    rsi_exit: float = 70.0
    initial_cash: float = 10000.0
    commission_bps: float = 0.0
    slippage_bps: float = 0.0
    max_weight: float = 1.0
    periods_per_year: int = 252
    risk_free_per_period: float = 0.0
    exchange_timezone: str = "America/New_York"
    strategy_definition: dict = None
    strategy_id: str = None
    adjustment: str = "total_return"
    allow_short: bool = False
    borrow_bps: float = 0.0  # annual borrow cost on short market value, accrued each period

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("symbol is required")
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        if self.strategy_id is not None and self.strategy_definition is None:
            raise ValueError('resolve the saved strategy ID to a definition before core execution')
        if self.strategy_definition is not None:
            from quanterm.strategies.builder import StrategyBuilder
            definition = StrategyBuilder.from_definition(self.strategy_definition).definition()
            object.__setattr__(self, "strategy_definition", definition)
            object.__setattr__(self, "strategy", definition["kind"])
        build_strategy(self)
        MovingAverageCross(self.fast, self.slow)
        NextOpenBroker(self.commission_bps, self.slippage_bps, self.max_weight)
        if not isfinite(self.initial_cash) or self.initial_cash <= 0:
            raise ValueError("initial_cash must be finite and positive")
        if type(self.periods_per_year) is not int or self.periods_per_year <= 0:
            raise ValueError("periods_per_year must be a positive integer")
        if not isfinite(self.risk_free_per_period) or self.risk_free_per_period <= -1:
            raise ValueError("risk_free_per_period must be finite and greater than -1")
        if self.adjustment not in ADJUSTMENTS:
            raise ValueError(f"adjustment must be one of {', '.join(ADJUSTMENTS)}")
        if not isinstance(self.allow_short, bool):
            raise ValueError("allow_short must be true or false")
        if isinstance(self.borrow_bps, bool) or not isinstance(self.borrow_bps, (int, float)) or not isfinite(self.borrow_bps) or not 0 <= self.borrow_bps <= 10000:
            raise ValueError("borrow_bps must be between 0 and 10000 (annual basis points)")


def _record(item: Any) -> Dict[str, Any]:
    """Shallow dataclass → dict; bars, snapshots, signals and fills hold only flat values (asdict deep-copies)."""
    return {field.name: getattr(item, field.name) for field in fields(item)}


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [_json_value(item) for item in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if isfinite(value) else None
    return value


ADJUSTMENT_NOTES = {
    "total_return": "total-return prices: splits and dividends are back-adjusted into OHLC, so dividends are reinvested",
    "split": "split-adjusted prices: dividends are ignored (price return only)",
    "raw": "as-traded prices: splits rescale the position and dividends are paid as cash at the ex-date open; signals use total-return prices",
}


EVALUATION_NOTES = {
    "batch": "signals computed in one pass over the feed after verifying that history prefixes give identical signals (no lookahead)",
    "per_bar": "signals computed bar by bar from the history available at each bar",
}


def _actions(rows: Iterable[Mapping[str, Any]]) -> Iterator[Dict[str, Any]]:
    for row in rows:
        action = {key: row[key] for key in ("dividend", "split_ratio", "dividend_source") if row.get(key)}
        if action:
            yield {"session": str(row.get("timestamp") or row.get("date") or row.get("session_date"))[:10], **action}


def _exposure(result: Any, symbol: str) -> Dict[str, Any]:
    """Net exposure over time, dollar delta now and beta to the traded instrument (its buy-and-hold)."""
    from quanterm.analytics.exposure import exposure, returns_of
    net = [point.quantity * point.mark / point.equity if point.equity else float("nan") for point in result.snapshots]
    equity = [point.equity for point in result.snapshots]
    marks = [point.mark for point in result.snapshots]
    final = result.snapshots[-1]
    return exposure(net, [abs(value) for value in net], equity, returns_of(equity), returns_of(marks),
                    dollar_delta=final.quantity * final.mark, reference=symbol)


def _signal_analysis(bars: Sequence[Bar], signals: Sequence[Any], closes: np.ndarray) -> Dict[str, Any]:
    """Forward returns after each position change, on the strategy's (adjusted) closes."""
    from quanterm.analytics.signals import analyze
    by_time = {signal.decision_time: signal.target_weight for signal in signals}
    targets = [by_time.get(bar.available_time) for bar in bars]
    return analyze(closes, [bar.close_time.isoformat() for bar in bars], targets)


def research_backtest(
    rows: Iterable[Mapping[str, Any]], config: ResearchConfig, *, source: str = "provided_rows",
    context: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    fetch: Optional[Callable[[str, str, str], Mapping[str, Any]]] = None,
    company_sources: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Backtest one instrument. Other instruments the strategy reads come from ``context`` rows
    ({symbol: rows}) or are fetched for the primary's date range, then aligned point in time."""
    rows = list(rows)
    prepared = prepare_rows(rows, config.symbol, config.adjustment)
    if not prepared:
        present = sorted({str(row.get("symbol") or row.get("SYMBOL") or "").strip().upper() for row in rows} - {""})
        raise ValueError(f"the market data has no bars for {config.symbol}" + (f"; it contains {', '.join(present[:5])}" if present else "")
                         + ". Load or fetch data for this symbol first.")
    raw = config.adjustment == "raw"
    plan = accounting_plan(prepared) if raw else None
    bars = tuple(DailyBarFeed(prepared, symbol=config.symbol, exchange_timezone=config.exchange_timezone, accept_actions=raw))

    class SnapshotFeed(BarFeed):
        def __iter__(self) -> Iterator[Bar]:
            return iter(bars)

    strategy = build_strategy(config)
    needed = strategy.required_symbols() - {config.symbol}
    company = strategy.required_company()
    provenance: list = []
    frames: Dict[str, Any] = {}
    decisions = pd.DatetimeIndex([pd.Timestamp(bar.available_time) for bar in bars])
    if needed:
        from .context import load as load_context
        frames, provenance = load_context(needed, decisions, supplied=context, fetch=fetch)
    if any(company.values()):
        from .company import COMPANY_KEY, company_frame
        frames[COMPANY_KEY] = company_frame(config.symbol, decisions, company, price_rows=rows, **(company_sources or {}))
        provenance.append({'symbol': config.symbol, 'source': 'company data', **{key: sorted(values) for key, values in company.items()}})
    if frames:
        strategy.set_context(frames)
    result = run_backtest(
        SnapshotFeed(), strategy, symbol=config.symbol, initial_cash=config.initial_cash,
        broker=NextOpenBroker(config.commission_bps, config.slippage_bps, config.max_weight, allow_short=config.allow_short),
        periods_per_year=config.periods_per_year, risk_free_per_period=config.risk_free_per_period,
        accounting=plan, exchange_timezone=config.exchange_timezone,
        allow_short=config.allow_short, borrow_rate_per_period=config.borrow_bps / 10000 / config.periods_per_year,
    )
    benchmark = run_backtest(
        SnapshotFeed(), BuyAndHold(), symbol=config.symbol, initial_cash=config.initial_cash,
        broker=NextOpenBroker(config.commission_bps, config.slippage_bps, config.max_weight),
        periods_per_year=config.periods_per_year, risk_free_per_period=config.risk_free_per_period,
        accounting=plan, exchange_timezone=config.exchange_timezone,
    )
    # Features follow the strategy's view: adjusted closes, even when trading raw prices.
    scale = [plan.signal_scale[bar.open_time.astimezone(ZoneInfo(config.exchange_timezone)).date()] if plan else 1.0 for bar in bars]
    closes = np.fromiter((bar.close * factor for bar, factor in zip(bars, scale)), dtype=np.float64)
    snapshot = _json_value([_record(bar) for bar in bars])
    data_hash = hashlib.sha256(json.dumps(snapshot, sort_keys=True, allow_nan=False).encode()).hexdigest()
    report = {
        "manifest": {
            "schema_version": 1, "engine_version": "reference-v1", "config": asdict(config),
            "strategy_definition": definition_from_config(config),
            "source": source, "input_sha256": data_hash, "bar_count": len(bars),
            "numpy_version": np.__version__,
            "adjustment": config.adjustment,
            "context": provenance,
            "evaluation": result.evaluation,
            "corporate_actions": [dict(row_action) for row_action in _actions(prepared)],
            "assumptions": [
                ADJUSTMENT_NOTES[config.adjustment],
                EVALUATION_NOTES[result.evaluation],
                *([f"reads {', '.join(item['symbol'] for item in provenance if item.get('source') != 'company data')}: each bar is visible only once its session has closed "
                   "(venue close or provider availability), aligned to this instrument's decision times"] if any(item.get('source') != 'company data' for item in provenance) else []),
                *(["company data: fundamentals count from the day after filing; events from their reaction session; options metrics from their capture time"] if any(company.values()) else []),
                "session dates use configured timezone and 09:30–16:00 unless explicit times supplied",
                "exchange holidays, missing sessions and early closes are not inferred",
                "close decisions fill no earlier than the next supplied session open",
                (f"single symbol, integer shares; shorting enabled: short sales fill at the next open, proceeds stay in cash, "
                 f"borrow costs {config.borrow_bps:g} bps a year on short market value, short positions pay dividends; no margin calls beyond positive equity"
                 if config.allow_short else
                 "single symbol, integer shares, long-only" + (f"; {result.metrics['ignored_shorts']} short signals were treated as flat" if result.metrics.get('ignored_shorts') else "")),
                "cash earns zero interest",
                "risk-free period return is for Sharpe only; periods/year assumes regular observations",
                "turnover is total filled notional divided by initial capital",
                "benchmark uses the same costs, weight cap and next-open convention",
                "Sharpe is undefined for fewer than two returns or near-zero variance",
                "historical population and adjustment provenance depend on the supplied source",
            ],
        },
        "inputs": snapshot,
        "features": {
            "returns": simple_returns(closes), "fast_sma": sma(closes, config.fast),
            "slow_sma": sma(closes, config.slow),
            "rolling_volatility": rolling_volatility(closes, max(2, config.slow), periods_per_year=config.periods_per_year),
        },
        "metrics": result.metrics, "benchmark_metrics": benchmark.metrics,
        "curves": {
            "timestamps": [point.timestamp for point in result.snapshots],
            "equity": [point.equity for point in result.snapshots],
            "benchmark_equity": [point.equity for point in benchmark.snapshots],
            "drawdown": drawdown_series([config.initial_cash, *(point.equity for point in result.snapshots)])[1:],
            "benchmark_drawdown": drawdown_series([config.initial_cash, *(point.equity for point in benchmark.snapshots)])[1:],
        },
        "snapshots": [_record(row) for row in result.snapshots],
        "signals": [_record(row) for row in result.signals],
        "fills": [{**_record(row), "position_after": after} for row, after in zip(result.fills, result.positions_after)],
        "pending_signal": _record(result.pending_signal) if result.pending_signal else None,
        "signal_analysis": _signal_analysis(bars, result.signals, closes),
        "exposure": _exposure(result, config.symbol),
    }
    return _json_value(report)
