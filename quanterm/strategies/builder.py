"""Central, framework-independent strategy registry and declarative builder.

Definitions are data, never executable user code. Every build owns fresh state.
"""
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from math import isfinite

from .base import BaseStrategy, Signal
from .trend import BuyAndHold, MovingAverageCross
from .technical import DonchianBreakout, BollingerMeanReversion, RSIMeanReversion
from .pairs import PairMeanReversion


@dataclass(frozen=True)
class StrategyType:
    factory: object
    mode: str
    defaults: dict


REGISTRY = {
    'buy_and_hold': StrategyType(BuyAndHold, 'single', {}),
    'moving_average': StrategyType(MovingAverageCross, 'single', {'fast':20,'slow':50}),
    'donchian': StrategyType(DonchianBreakout, 'single', {'lookback':20}),
    'bollinger': StrategyType(BollingerMeanReversion, 'single', {'lookback':20,'entry':2.0,'exit':0.0}),
    'rsi': StrategyType(RSIMeanReversion, 'single', {'lookback':20,'entry':30.0,'exit':70.0}),
    'pair_ratio': StrategyType(partial(PairMeanReversion, 'pair_ratio'), 'pair', {'lookback':20,'entry':2.0,'exit':0.5,'stop':4.0}),
    'pair_ols': StrategyType(partial(PairMeanReversion, 'pair_ols'), 'pair', {'lookback':20,'entry':2.0,'exit':0.5,'stop':4.0}),
}


class CombinedStrategy(BaseStrategy):
    """Combine completed-bar targets after every child has warmed up."""
    def __init__(self, children, operator):
        self.children, self.operator = children, operator
        self.reset()

    def reset(self):
        for child in self.children:
            child.reset()

    def required_symbols(self):
        return set().union(*(child.required_symbols() for child in self.children))

    def required_company(self):
        need = {'metrics': set(), 'events': set(), 'options': set(), 'news': set()}
        for child in self.children:
            for key, values in child.required_company().items():
                need[key] |= values
        return need

    def set_context(self, frames):
        for child in self.children:
            child.set_context(frames)

    def _combine(self, bar, signals):
        if any(signal is None for signal in signals):
            return None
        weights = [signal.target_weight for signal in signals]
        weight = min(weights) if self.operator == 'all' else max(weights)
        return Signal(bar.symbol, bar.available_time, weight, 'combined_' + self.operator)

    def on_bar(self, bar):
        return self._combine(bar, [child.on_bar(bar) for child in self.children])

    def precompute(self, bars):
        """Batch only when every child can (each child runs its own causality check)."""
        columns = []
        for child in self.children:
            child.reset()
            result = child.precompute(bars)
            if result is None:
                for other in self.children:
                    other.reset()
                return None
            columns.append(result)
        return [self._combine(bar, list(signals)) for bar, signals in zip(bars, zip(*columns))]


class StrategyBuilder:
    """Fluent builder for built-ins, parameter presets and composed strategies."""
    def __init__(self, kind='buy_and_hold'):
        self._definition = {'kind':kind, 'parameters':{}}

    @classmethod
    def from_definition(cls, definition):
        instance = cls()
        instance._definition = deepcopy(definition)
        instance.definition()  # validate eagerly
        return instance

    def with_parameters(self, **parameters):
        self._definition.setdefault('parameters', {}).update(deepcopy(parameters))
        return self

    def combine(self, operator, *definitions):
        self._definition = {'kind':'combine', 'operator':operator, 'children':deepcopy(list(definitions))}
        return self

    def definition(self):
        return self._normalize(self._definition, 0, [0])

    @classmethod
    def _normalize(cls, definition, depth, count):
        count[0] += 1
        if depth > 4 or count[0] > 32:
            raise ValueError('strategy definition exceeds depth 4 or 32 nodes')
        if not isinstance(definition, dict) or not isinstance(definition.get('kind'), str):
            raise ValueError('strategy definition requires a kind')
        kind = definition['kind']
        if kind == 'custom':
            if set(definition) - {'kind', 'key', 'params'}:
                raise ValueError('unknown custom strategy fields')
            params = definition.get('params') or {}
            if not isinstance(params, dict):
                raise ValueError('custom strategy params must be an object')
            from .custom import CustomStrategy
            CustomStrategy(definition.get('key'), params)  # Fail early: unknown module or bad params.
            return {'kind': 'custom', 'key': definition['key'], 'params': params}
        if kind == 'model':
            if set(definition) - {'kind', 'model_id', 'threshold'}:
                raise ValueError('unknown model strategy fields')
            key, threshold = definition.get('model_id'), definition.get('threshold')
            if not isinstance(key, str) or len(key) != 32:
                raise ValueError('model strategies need a registered model_id')
            if threshold is not None and (type(threshold) not in (int, float) or not isfinite(threshold)):
                raise ValueError('threshold must be a finite number')
            from .model import ModelStrategy
            ModelStrategy(key, threshold)  # Fail early if the artifact is missing or incompatible.
            return {'kind': 'model', 'model_id': key, **({'threshold': float(threshold)} if threshold is not None else {})}
        if kind == 'pipeline':
            from quanterm.research import blocks
            if set(definition) - {'kind', 'blocks', 'signal', 'score'}:
                raise ValueError('unknown pipeline fields')
            pipeline = blocks.validate({key: definition[key] for key in ('blocks', 'signal', 'score') if key in definition})
            if not pipeline.get('signal'):
                raise ValueError('saved pipelines need a signal')
            return {'kind': 'pipeline', **pipeline}
        if kind == 'combine':
            if set(definition) - {'kind','operator','children'}:
                raise ValueError('unknown combination fields')
            children = definition.get('children')
            if definition.get('operator') not in ('all','any') or not isinstance(children,list) or not 2 <= len(children) <= 8:
                raise ValueError('combine requires all/any and 2–8 children')
            normalized = [cls._normalize(child, depth+1, count) for child in children]
            if any(cls.mode_of(child) != 'single' for child in normalized):
                raise ValueError('combinations support single-instrument strategies only')
            return {'kind':kind,'operator':definition['operator'],'children':normalized}
        if kind not in REGISTRY or set(definition) - {'kind','parameters'}:
            raise ValueError('unknown strategy kind or definition fields')
        entry = REGISTRY[kind]
        supplied = definition.get('parameters', {})
        if not isinstance(supplied,dict) or set(supplied)-set(entry.defaults):
            raise ValueError('unknown parameters for ' + kind)
        parameters = {**entry.defaults, **supplied}
        for key,value in parameters.items():
            if type(value) not in (int,float) or not isfinite(value):
                raise ValueError('strategy parameters must be finite numbers')
            if key in ('fast','slow','lookback') and (type(value) is not int or not 1 <= value <= 2000):
                raise ValueError('windows must be integers in [1, 2000]')
        try:
            entry.factory(**parameters)
        except (TypeError, OverflowError) as exc:
            raise ValueError('invalid parameters for ' + kind) from exc
        return {'kind':kind,'parameters':parameters}

    @staticmethod
    def mode_of(definition):
        return 'single' if definition['kind'] in ('combine', 'pipeline', 'model', 'custom') else REGISTRY[definition['kind']].mode

    @property
    def mode(self):
        return self.mode_of(self.definition())

    def build(self, *, mode=None):
        definition = self.definition()
        if mode is not None and self.mode_of(definition) != mode:
            raise ValueError('strategy requires ' + self.mode_of(definition) + '-instrument execution')
        return self._build(definition)

    @classmethod
    def _build(cls, definition):
        if definition['kind']=='custom':
            from .custom import CustomStrategy
            return CustomStrategy(definition['key'], definition.get('params'))
        if definition['kind']=='model':
            from .model import ModelStrategy
            return ModelStrategy(definition['model_id'], definition.get('threshold'))
        if definition['kind']=='pipeline':
            from .pipeline import PipelineStrategy
            return PipelineStrategy({key: value for key, value in definition.items() if key != 'kind'})
        if definition['kind']=='combine':
            return CombinedStrategy([cls._build(child) for child in definition['children']], definition['operator'])
        return REGISTRY[definition['kind']].factory(**definition['parameters'])


def strategy_catalog():
    return [{'kind':key,'mode':entry.mode,'parameters':deepcopy(entry.defaults)} for key,entry in REGISTRY.items()]
