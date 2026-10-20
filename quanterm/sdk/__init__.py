"""QuanTerm Strategy SDK: write strategies as local Python modules.

Put a module in the strategy folder (``QUANTERM_STRATEGY_PATH``, default ``./user_strategies``)::

    from dataclasses import dataclass
    from quanterm.sdk import Panel, Strategy

    class Momentum(Strategy):
        name = 'Volatility-filtered momentum'

        @dataclass
        class Params:
            lookback: int = 120
            vol_cap: float = 0.35

        def features(self, panel: Panel):
            close = panel.close()
            return {'momentum': close / close.shift(self.params.lookback) - 1,
                    'vol': close.pct_change().rolling(20).std() * 252 ** 0.5}

        def signals(self, panel: Panel):
            f = self.features(panel)
            return ((f['momentum'] > 0) & (f['vol'] < self.params.vol_cap)).astype(float)

Rules: ``signals`` returns target weights in [0, 1] ([-1, 1] with ``allow_short = True``) indexed by the primary
instrument's dates, using only data up to each date. ``quanterm-sdk check``
verifies shape, determinism, timing and the absence of lookahead.
Modules are trusted local code: they run with the server's permissions.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, ClassVar, Dict, Mapping, Optional

import pandas as pd

__all__ = ['Panel', 'Strategy', 'PortfolioStrategy', 'Context']


class Panel:
    """Aligned daily OHLCV frames keyed by symbol. ``primary`` is the instrument being traded."""

    def __init__(self, frames: Mapping[str, pd.DataFrame], primary: str) -> None:
        if primary not in frames:
            raise ValueError(f'primary instrument {primary} is missing')
        self.frames, self.primary = dict(frames), primary

    def __getitem__(self, symbol: str) -> pd.DataFrame:
        return self.frames[symbol]

    def __contains__(self, symbol: str) -> bool:
        return symbol in self.frames

    @property
    def symbols(self) -> list[str]:
        return list(self.frames)

    @property
    def index(self) -> pd.DatetimeIndex:
        return self.frames[self.primary].index

    def close(self, symbol: Optional[str] = None) -> pd.Series:
        """Close prices aligned to the primary instrument's dates (others are forward-filled)."""
        series = self.frames[symbol or self.primary]['close'].astype(float)
        if symbol and symbol != self.primary:
            series = series.reindex(series.index.union(self.index)).ffill().reindex(self.index)
        return series

    def truncate(self, end: pd.Timestamp) -> 'Panel':
        return Panel({symbol: frame[frame.index <= end] for symbol, frame in self.frames.items()}, self.primary)


@dataclass
class Context:
    """Helpers available to strategies as ``self.ctx``.

    ``fundamentals(symbol, index)`` returns point-in-time fundamentals and valuation ratios
    (pe_ttm, ps_ttm, pb, market_cap, margins, growth…) on each date of ``index``; a value is
    visible only from the day after it was filed. ``events(symbol, index, types=('earnings',))``
    returns the company's events whose reaction session falls in ``index``. Both cache in memory,
    so calling them from ``signals`` on every bar is cheap.
    """
    blocks: Any = None   # quanterm.research.blocks (evaluate declarative blocks inside code)
    stats: Any = None    # quanterm.research.stats
    load_model: Any = None  # load a registered ML model artifact by ID
    fundamentals: Any = None
    events: Any = None
    options: Any = None  # options(symbol, index) → point-in-time options metrics (IV, skew, put/call, gamma exposure)
    news: Any = None  # news(symbol, index) → mentions, sentiment, bullish share and buzz from news/social published before each close

    @classmethod
    def default(cls) -> 'Context':
        from quanterm.ml.registry import load_artifact
        from quanterm.research import blocks, stats
        return cls(blocks=blocks, stats=stats, load_model=load_artifact, fundamentals=_fundamentals, events=_events, options=_options, news=_news)


_MEMO: Dict[tuple, Any] = {}


def _memo(key: tuple, build: Any) -> Any:
    if key not in _MEMO:
        _MEMO[key] = build()
    return _MEMO[key]


def _fundamentals(symbol: str, index: pd.DatetimeIndex, metrics: Optional[tuple] = None) -> pd.DataFrame:
    from quanterm.feeds.history import HistoryService
    from quanterm.fundamentals import DEFAULT_DAILY, FundamentalsService
    target = pd.DatetimeIndex(index)
    target = target.tz_localize('UTC') if target.tz is None else target
    metrics = tuple(metrics or DEFAULT_DAILY)
    key = ('fundamentals', symbol.upper(), metrics)
    cached = _MEMO.get(key)
    if cached is None or cached.index.min() > target.min():
        # Computed once over all history through today; engine calls on growing prefixes just slice it.
        first = min(target.min(), cached.index.min()) if cached is not None else target.min()
        rows = HistoryService().fetch(symbol, first.date().isoformat(), pd.Timestamp.now(tz='UTC').date().isoformat())['rows']
        sessions = pd.DatetimeIndex([pd.Timestamp(str(row['timestamp'])[:10], tz='UTC') for row in rows])
        service = _memo(('fundamentals-service',), FundamentalsService)
        cached = _MEMO[key] = service.daily(symbol, sessions.union(target), metrics=metrics, price_rows=rows)
    if target.isin(cached.index).all():
        return cached.loc[target]
    return cached.reindex(cached.index.union(target)).ffill().reindex(target)


def _options(symbol: str, index: pd.DatetimeIndex, metrics: Optional[tuple] = None) -> pd.DataFrame:
    from quanterm.options.service import OptionsMetricsService
    from quanterm.research.context import session_times
    from quanterm.tasks.worker import worker_store
    index = pd.DatetimeIndex(index)
    dates = pd.DatetimeIndex([stamp.tz_convert(None).normalize() if stamp.tzinfo else stamp.normalize() for stamp in index])
    service = _memo(('options-service',), lambda: OptionsMetricsService(worker_store()))
    frame = service.daily(symbol, session_times(dates, symbol), metrics)
    frame.index = index
    return frame


def _news(symbol: str, index: pd.DatetimeIndex, metrics: Optional[tuple] = None) -> pd.DataFrame:
    from quanterm.news.service import NewsService
    from quanterm.research.context import session_times
    from quanterm.tasks.worker import worker_store
    index = pd.DatetimeIndex(index)
    dates = pd.DatetimeIndex([stamp.tz_convert(None).normalize() if stamp.tzinfo else stamp.normalize() for stamp in index])
    service = _memo(('news-service',), lambda: NewsService(worker_store()))
    frame = service.daily(symbol, session_times(dates, symbol), metrics)
    frame.index = index
    return frame


def _events(symbol: str, index: pd.DatetimeIndex, types: tuple = ('earnings',)) -> pd.DataFrame:
    from quanterm.events import EventsService
    index = pd.DatetimeIndex(index)
    key = ('events', symbol.upper(), tuple(types))
    found = _memo(key, lambda: EventsService().events(symbol, '1994-01-01', pd.Timestamp.now(tz='UTC').date().isoformat(), types=list(types))['events'])
    frame = pd.DataFrame(found)
    if frame.empty:
        return frame
    sessions = pd.to_datetime(frame['session'], utc=True)
    return frame[(sessions >= index.min()) & (sessions <= index.max())].reset_index(drop=True)


class Strategy(ABC):
    """Base class for SDK strategies. Subclasses set ``name`` and may define a nested ``Params`` dataclass."""
    name: ClassVar[str] = ''
    version: ClassVar[str] = '0.1'
    description: ClassVar[str] = ''
    kind: ClassVar[str] = 'single'  # 'portfolio' for PortfolioStrategy
    universe: ClassVar[tuple] = ()  # extra instruments the strategy reads (beyond the primary)
    allow_short: ClassVar[bool] = False  # True: signals may be in [-1, 1]; backtests still need shorting enabled

    @dataclass
    class Params:
        pass

    def __init__(self, params: Optional[Any] = None, ctx: Optional[Context] = None) -> None:
        self.params = params if params is not None else self.Params()
        self.ctx = ctx or Context.default()

    @classmethod
    def param_schema(cls) -> list[Dict[str, Any]]:
        if not is_dataclass(cls.Params):
            return []
        out = []
        for field in fields(cls.Params):
            kind = field.type if isinstance(field.type, str) else getattr(field.type, '__name__', str(field.type))
            out.append({'name': field.name, 'kind': kind, 'default': field.default if not callable(field.default) else None})
        return out

    @classmethod
    def build_params(cls, values: Optional[Mapping[str, Any]] = None) -> Any:
        values = dict(values or {})
        known = {field.name: field for field in fields(cls.Params)} if is_dataclass(cls.Params) else {}
        unknown = set(values) - set(known)
        if unknown:
            raise ValueError(f'unknown parameters: {", ".join(sorted(unknown))}')
        typed = {}
        for name, value in values.items():
            default = known[name].default
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    raise ValueError(f'{name} must be true or false')
            elif isinstance(default, int) and not isinstance(default, bool):
                if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
                    raise ValueError(f'{name} must be a whole number')
                value = int(value)
            elif isinstance(default, float):
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f'{name} must be a number')
                value = float(value)
            elif isinstance(default, str) and not isinstance(value, str):
                raise ValueError(f'{name} must be text')
            typed[name] = value
        return cls.Params(**typed)

    def features(self, panel: Panel) -> Mapping[str, pd.Series]:
        """Optional numeric series shown in research charts (and usable inside ``signals``)."""
        return {}

    def fit(self, panel: Panel) -> None:
        """Optional: estimate state from history. Called before ``signals`` with the same panel."""

    @abstractmethod
    def signals(self, panel: Panel) -> pd.Series:
        """Target weight per primary-instrument date, in [0, 1] (or [-1, 1] when ``allow_short``), using only data up to that date."""


class PortfolioStrategy(Strategy):
    """Cross-sectional strategy for portfolio backtests: target weights across a universe.

    Implement ``weights(panel)`` returning a DataFrame indexed by session with one column per
    universe symbol, using only data up to each session. Positive weights are long, negative
    short (only when the backtest allows shorting); rows with all NaN mean "no decision yet".
    ``panel.frames`` holds every universe symbol's OHLCV, aligned to the same sessions.
    """
    kind: ClassVar[str] = 'portfolio'

    @abstractmethod
    def weights(self, panel: Panel) -> pd.DataFrame:
        """Target weight per session (rows) and symbol (columns)."""

    def signals(self, panel: Panel) -> pd.Series:
        raise TypeError(f'{self.name or type(self).__name__} is a portfolio strategy; run it in a portfolio backtest')
