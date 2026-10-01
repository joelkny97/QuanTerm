"""Compatibility adapter: legacy research configs use the central builder."""
from .builder import REGISTRY, StrategyBuilder

STRATEGIES = tuple(key for key, value in REGISTRY.items() if value.mode == 'single')


def definition_from_config(config):
    if getattr(config, 'strategy_definition', None) is not None:
        return StrategyBuilder.from_definition(config.strategy_definition).definition()
    kind = config.strategy
    parameters = {}
    if kind == 'moving_average':
        parameters = {'fast':config.fast, 'slow':config.slow}
    elif kind in ('donchian','bollinger','rsi'):
        parameters = {'lookback':config.lookback}
        if kind != 'donchian':
            parameters.update(entry=getattr(config,kind+'_entry'), exit=getattr(config,kind+'_exit'))
    elif kind in ('pair_ratio','pair_ols'):
        parameters = {key:getattr(config,key) for key in ('lookback','entry','exit','stop')}
    return StrategyBuilder(kind).with_parameters(**parameters).definition()


def build_strategy(config, *, mode='single'):
    return StrategyBuilder.from_definition(definition_from_config(config)).build(mode=mode)
