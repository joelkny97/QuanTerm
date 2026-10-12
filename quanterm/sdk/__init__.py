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

Rules: ``signals`` returns target weights in [0, 1] indexed by the primary
instrument's dates, using only data up to each date. ``quanterm-sdk check``
verifies shape, determinism, timing and the absence of lookahead.
Modules are trusted local code: they run with the server's permissions.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, ClassVar, Dict, Mapping, Optional

import pandas as pd

__all__ = ['Panel', 'Strategy', 'Context']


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
    """Helpers available to strategies as ``self.ctx``."""
    blocks: Any = None   # quanterm.research.blocks (evaluate declarative blocks inside code)
    stats: Any = None    # quanterm.research.stats
    load_model: Any = None  # load a registered ML model artifact by ID

    @classmethod
    def default(cls) -> 'Context':
        from quanterm.ml.registry import load_artifact
        from quanterm.research import blocks, stats
        return cls(blocks=blocks, stats=stats, load_model=load_artifact)


class Strategy(ABC):
    """Base class for SDK strategies. Subclasses set ``name`` and may define a nested ``Params`` dataclass."""
    name: ClassVar[str] = ''
    version: ClassVar[str] = '0.1'
    description: ClassVar[str] = ''
    universe: ClassVar[tuple] = ()  # extra instruments the strategy reads (beyond the primary)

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
        """Target weight per primary-instrument date, in [0, 1], using only data up to that date."""
