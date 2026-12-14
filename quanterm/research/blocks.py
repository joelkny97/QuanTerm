"""Declarative research blocks: transforms, cross-asset features, conditions and a signal.

A pipeline is JSON data, never executable code:

    {"blocks": [{"id": "fast", "op": "sma", "input": "close", "params": {"window": 20}},
                {"id": "slow", "op": "sma", "input": "close", "params": {"window": 50}},
                {"id": "up",   "op": "gt",  "input": "fast",  "params": {"other": "slow"}}],
     "signal": {"entry": "up", "mode": "state"}, "score": "fast"}

Every operation is causal: the value at bar t uses only bars <= t. Positions are
decided on bar t's completed data; diagnostics apply them from bar t+1.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional

import numpy as np
import pandas as pd

FIELDS = ('open', 'high', 'low', 'close', 'volume')
MAX_BLOCKS = 40
MAX_WINDOW = 1000
_ID = re.compile(r'[a-z][a-z0-9_]{0,31}')


@dataclass(frozen=True)
class Param:
    name: str
    kind: str  # int | float | series | symbol | field | series_list | choice
    default: Any = None
    low: Optional[float] = None
    high: Optional[float] = None
    optional: bool = False
    label: str = ''
    choices: tuple = ()


@dataclass(frozen=True)
class BlockType:
    op: str
    label: str
    category: str  # transform | cross | arithmetic | condition | logic
    output: str    # series | bool
    params: tuple = ()
    takes_input: bool = True
    overlay: bool = False  # plotted on the price scale
    description: str = ''
    fn: Callable[..., pd.Series] = field(default=lambda *a, **k: None, repr=False, compare=False)


def _window(name: str = 'window', default: int = 20, label: str = 'Window (bars)') -> Param:
    return Param(name, 'int', default, 1, MAX_WINDOW, label=label)


def _rsi(x: pd.Series, window: int) -> pd.Series:
    change = x.diff()
    gains = change.clip(lower=0).rolling(window).sum()
    losses = (-change.clip(upper=0)).rolling(window).sum()
    total = gains + losses
    return (100 * gains / total).where(total != 0, 50.0)


def _rolling_beta(y: pd.Series, x: pd.Series, window: int) -> pd.Series:
    return y.rolling(window).cov(x) / x.rolling(window).var()


def _spread(y: pd.Series, x: pd.Series, window: int) -> pd.Series:
    beta = _rolling_beta(y, x, window)
    alpha = y.rolling(window).mean() - beta * x.rolling(window).mean()
    return y - (alpha + beta * x)


def _rank(x: pd.Series, window: int) -> pd.Series:
    from quanterm import native
    return pd.Series(native.rolling_rank(x.to_numpy(dtype=float), window), index=x.index)


def _cross(direction: int) -> Callable[..., pd.Series]:
    def run(x: pd.Series, other: pd.Series) -> pd.Series:
        above = x > other
        previous = above.shift(1, fill_value=False).astype(bool)
        valid = x.notna() & other.notna() & x.shift(1).notna() & other.shift(1).notna()
        return ((above & ~previous) if direction > 0 else (~above & previous)) & valid
    return run


# Company data (point in time, for the instrument being evaluated): see quanterm/research/company.py.
FUNDAMENTAL_METRICS = ('pe_ttm', 'ps_ttm', 'pb', 'earnings_yield', 'fcf_yield', 'gross_margin', 'operating_margin', 'net_margin', 'roe',
                       'debt_to_equity', 'revenue_growth_yoy', 'eps_growth_yoy', 'market_cap', 'revenue_ttm', 'net_income_ttm', 'eps_diluted_ttm')
OPTION_METRICS = ('atm_iv_30', 'atm_iv_90', 'term_slope', 'skew_25d', 'put_call_volume', 'put_call_oi', 'gamma_exposure', 'delta_exposure',
                  'dealer_gamma_exposure', 'dealer_gamma_norm', 'gamma_flip', 'spot_vs_flip', 'realized_vol_20', 'iv_rv_spread')
NEWS_METRICS = ('mentions', 'news_count', 'social_count', 'sentiment', 'bullish_share', 'buzz')
EVENT_KINDS = ('earnings', 'dividend', 'split', 'management_change', 'acquisition', 'material_agreement', 'restatement', 'quarterly_report', 'annual_report')
COMPANY_KEY = '__company__'

OTHER = (Param('other', 'series', optional=True, label='Compare with series'), Param('value', 'float', optional=True, label='…or a constant'))
CROSS_ARGS = (Param('symbol', 'symbol', label='Other instrument'), Param('field', 'field', 'close', label='Other field'))

BLOCKS: Dict[str, BlockType] = {block.op: block for block in (
    # Transforms
    BlockType('returns', 'Returns', 'transform', 'series', (Param('periods', 'int', 1, 1, MAX_WINDOW, label='Periods'),), fn=lambda x, periods: x.pct_change(periods, fill_method=None), description='Simple return over N bars.'),
    BlockType('log_returns', 'Log returns', 'transform', 'series', (Param('periods', 'int', 1, 1, MAX_WINDOW, label='Periods'),), fn=lambda x, periods: np.log(x / x.shift(periods)), description='Log return over N bars.'),
    BlockType('momentum', 'Momentum', 'transform', 'series', (_window(),), fn=lambda x, window: x / x.shift(window) - 1, description='Change versus N bars ago.'),
    BlockType('sma', 'Simple moving average', 'transform', 'series', (_window(),), overlay=True, fn=lambda x, window: x.rolling(window).mean()),
    BlockType('ema', 'Exponential moving average', 'transform', 'series', (_window('span', 20, 'Span (bars)'),), overlay=True, fn=lambda x, span: x.ewm(span=span, adjust=False, min_periods=span).mean()),
    BlockType('std', 'Rolling standard deviation', 'transform', 'series', (_window(),), fn=lambda x, window: x.rolling(window).std(ddof=0)),
    BlockType('zscore', 'Rolling z-score', 'transform', 'series', (_window(),), fn=lambda x, window: (x - x.rolling(window).mean()) / x.rolling(window).std(ddof=0), description='Distance from the rolling mean in standard deviations.'),
    BlockType('rsi', 'RSI', 'transform', 'series', (_window(default=14),), fn=_rsi, description='Gains share of total movement over the window (0–100).'),
    BlockType('pctb', 'Bollinger %B', 'transform', 'series', (_window(), Param('k', 'float', 2.0, 0.1, 10, label='Band width (σ)')),
              fn=lambda x, window, k: (x - (x.rolling(window).mean() - k * x.rolling(window).std(ddof=0))) / (2 * k * x.rolling(window).std(ddof=0))),
    BlockType('volatility', 'Annualized volatility', 'transform', 'series', (_window(), Param('periods_per_year', 'int', 252, 1, 100000, label='Periods per year')),
              fn=lambda x, window, periods_per_year: x.pct_change(fill_method=None).rolling(window).std() * math.sqrt(periods_per_year)),
    BlockType('rolling_max', 'Rolling high', 'transform', 'series', (_window(),), overlay=True, fn=lambda x, window: x.rolling(window).max()),
    BlockType('rolling_min', 'Rolling low', 'transform', 'series', (_window(),), overlay=True, fn=lambda x, window: x.rolling(window).min()),
    BlockType('rank', 'Rolling percentile rank', 'transform', 'series', (_window(default=60),), fn=_rank),
    BlockType('lag', 'Lag', 'transform', 'series', (Param('periods', 'int', 1, 1, MAX_WINDOW, label='Periods'),), fn=lambda x, periods: x.shift(periods)),
    BlockType('diff', 'Difference', 'transform', 'series', (Param('periods', 'int', 1, 1, MAX_WINDOW, label='Periods'),), fn=lambda x, periods: x.diff(periods)),
    # Cross-asset
    BlockType('ratio', 'Price ratio', 'cross', 'series', CROSS_ARGS, fn=lambda x, other: x / other, description='This series divided by another instrument.'),
    BlockType('spread', 'Rolling OLS spread', 'cross', 'series', CROSS_ARGS + (_window(default=60),), fn=lambda x, other, window: _spread(x, other, window), description='Residual of a rolling regression on another instrument.'),
    BlockType('corr', 'Rolling return correlation', 'cross', 'series', CROSS_ARGS + (_window(default=60),), fn=lambda x, other, window: x.pct_change(fill_method=None).rolling(window).corr(other.pct_change(fill_method=None))),
    BlockType('beta', 'Rolling return beta', 'cross', 'series', CROSS_ARGS + (_window(default=60),), fn=lambda x, other, window: _rolling_beta(x.pct_change(fill_method=None), other.pct_change(fill_method=None), window)),
    BlockType('external', 'External series', 'cross', 'series', CROSS_ARGS, takes_input=False, overlay=False,
              fn=lambda x, other: other.ffill(), description='Another dataset (e.g. a FRED macro series) aligned to these dates; last known value carried forward.'),
    # Company data
    BlockType('fundamental', 'Fundamental', 'company', 'series', (Param('metric', 'choice', 'pe_ttm', label='Metric', choices=FUNDAMENTAL_METRICS),), takes_input=False,
              description='Point-in-time fundamental or valuation ratio of this instrument; a filing counts from the day after it was filed.'),
    BlockType('options_metric', 'Options metric', 'company', 'series', (Param('metric', 'choice', 'atm_iv_30', label='Metric', choices=OPTION_METRICS),), takes_input=False,
              description='Options-implied metric of this instrument (IV, skew, put/call, gamma exposure) from daily chain captures; history starts when capture starts.'),
    BlockType('news_metric', 'News & social metric', 'company', 'series', (Param('metric', 'choice', 'buzz', label='Metric', choices=NEWS_METRICS),), takes_input=False,
              description='Mentions, sentiment, bullish share or buzz from news and social items published before each session close.'),
    BlockType('days_since_event', 'Sessions since event', 'company', 'series', (Param('event', 'choice', 'earnings', label='Event', choices=EVENT_KINDS),), takes_input=False,
              description='Sessions since the latest event of this kind (0 on its reaction session).'),
    BlockType('event_window', 'Within N sessions of event', 'company', 'bool',
              (Param('event', 'choice', 'earnings', label='Event', choices=EVENT_KINDS), Param('sessions', 'int', 5, 0, 250, label='Sessions after')), takes_input=False,
              description='True from an event\'s reaction session through N sessions after it.'),
    # Arithmetic
    BlockType('add', 'Add', 'arithmetic', 'series', OTHER, fn=lambda x, other: x + other),
    BlockType('sub', 'Subtract', 'arithmetic', 'series', OTHER, fn=lambda x, other: x - other),
    BlockType('mul', 'Multiply', 'arithmetic', 'series', OTHER, fn=lambda x, other: x * other),
    BlockType('div', 'Divide', 'arithmetic', 'series', OTHER, fn=lambda x, other: x / other.replace(0, np.nan)),
    # Conditions
    BlockType('gt', 'Greater than', 'condition', 'bool', OTHER, fn=lambda x, other: (x > other) & x.notna() & other.notna()),
    BlockType('lt', 'Less than', 'condition', 'bool', OTHER, fn=lambda x, other: (x < other) & x.notna() & other.notna()),
    BlockType('cross_above', 'Crosses above', 'condition', 'bool', OTHER, fn=_cross(1)),
    BlockType('cross_below', 'Crosses below', 'condition', 'bool', OTHER, fn=_cross(-1)),
    BlockType('between', 'Between', 'condition', 'bool', (Param('low', 'float', 0.0, label='Low'), Param('high', 'float', 1.0, label='High')),
              fn=lambda x, low, high: (x >= low) & (x <= high)),
    # Logic
    BlockType('all', 'All of', 'logic', 'bool', (Param('inputs', 'series_list', label='Conditions'),), takes_input=False),
    BlockType('any', 'Any of', 'logic', 'bool', (Param('inputs', 'series_list', label='Conditions'),), takes_input=False),
    BlockType('not', 'Not', 'logic', 'bool', (), fn=lambda x: ~x.fillna(False).astype(bool)),
)}


def catalog() -> list[Dict[str, Any]]:
    """Block metadata for building forms in the UI."""
    return [{'op': b.op, 'label': b.label, 'category': b.category, 'output': b.output, 'takes_input': b.takes_input, 'overlay': b.overlay, 'description': b.description,
             'params': [{'name': p.name, 'kind': p.kind, 'default': p.default, 'min': p.low, 'max': p.high, 'optional': p.optional, 'label': p.label or p.name,
                         **({'choices': list(p.choices)} if p.choices else {})} for p in b.params]}
            for b in BLOCKS.values()]


def _number(value: Any, param: Param) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{param.name} must be a finite number')
    if param.kind == 'int' and int(value) != value:
        raise ValueError(f'{param.name} must be a whole number')
    if (param.low is not None and value < param.low) or (param.high is not None and value > param.high):
        raise ValueError(f'{param.name} must be between {param.low:g} and {param.high:g}')
    return int(value) if param.kind == 'int' else float(value)


def validate(pipeline: Any, *, symbols: Optional[set] = None) -> Dict[str, Any]:
    """Normalize a pipeline; raise ValueError with a user-facing message when invalid."""
    from quanterm.core.instruments import validate_symbol
    if not isinstance(pipeline, dict) or not isinstance(pipeline.get('blocks'), list):
        raise ValueError('pipeline requires a list of blocks')
    if set(pipeline) - {'blocks', 'signal', 'score'}:
        raise ValueError('unknown pipeline fields')
    raw_blocks = pipeline['blocks']
    if not 1 <= len(raw_blocks) <= MAX_BLOCKS:
        raise ValueError(f'use 1–{MAX_BLOCKS} blocks')
    outputs: Dict[str, str] = {name: 'series' for name in FIELDS}
    blocks = []
    for index, raw in enumerate(raw_blocks):
        where = f'block {index + 1}'
        if not isinstance(raw, dict) or set(raw) - {'id', 'op', 'input', 'params'}:
            raise ValueError(f'{where}: expected id, op, input and params')
        key, op = raw.get('id'), raw.get('op')
        if not isinstance(key, str) or not _ID.fullmatch(key) or key in outputs:
            raise ValueError(f'{where}: id must be a unique lowercase name (letters, digits, underscore) and not a price field')
        if op not in BLOCKS:
            raise ValueError(f'{where}: unknown operation {op!r}')
        block, where = BLOCKS[op], f'block "{key}"'
        params = raw.get('params') or {}
        if not isinstance(params, dict) or set(params) - {p.name for p in block.params}:
            raise ValueError(f'{where}: unknown parameters')
        normalized: Dict[str, Any] = {}
        if block.takes_input:
            source = raw.get('input', 'close')
            if source not in outputs:
                raise ValueError(f'{where}: input must be a price field or an earlier block')
            if block.category in ('transform', 'cross', 'arithmetic', 'condition') and outputs[source] != 'series':
                raise ValueError(f'{where}: input must be numeric, not a condition')
            if op == 'not' and outputs[source] != 'bool':
                raise ValueError(f'{where}: "not" needs a condition input')
        for param in block.params:
            value = params.get(param.name, param.default)
            if value is None:
                continue
            if param.kind in ('int', 'float'):
                normalized[param.name] = _number(value, param)
            elif param.kind == 'series':
                if value not in outputs or outputs[value] != 'series':
                    raise ValueError(f'{where}: {param.name} must reference a price field or an earlier numeric block')
                normalized[param.name] = value
            elif param.kind == 'symbol':
                normalized[param.name] = validate_symbol(value)
                if symbols is not None and normalized[param.name] not in symbols:
                    raise ValueError(f'{where}: add {normalized[param.name]} to the instruments to use it')
            elif param.kind == 'choice':
                if value not in param.choices:
                    raise ValueError(f'{where}: {param.name} must be one of {", ".join(param.choices)}')
                normalized[param.name] = value
            elif param.kind == 'field':
                if value not in FIELDS:
                    raise ValueError(f'{where}: field must be one of {", ".join(FIELDS)}')
                normalized[param.name] = value
            elif param.kind == 'series_list':
                if not isinstance(value, list) or not 2 <= len(value) <= 8 or any(item not in outputs or outputs[item] != 'bool' for item in value):
                    raise ValueError(f'{where}: choose 2–8 earlier conditions')
                normalized[param.name] = list(value)
        if any(p.name == 'other' for p in block.params) and ('other' in normalized) == ('value' in normalized):
            raise ValueError(f'{where}: compare with either a series or a constant')
        if op == 'between' and normalized['low'] > normalized['high']:
            raise ValueError(f'{where}: low must not exceed high')
        blocks.append({'id': key, 'op': op, **({'input': raw.get('input', 'close')} if block.takes_input else {}), 'params': normalized})
        outputs[key] = block.output
    signal = pipeline.get('signal')
    result: Dict[str, Any] = {'blocks': blocks}
    if signal is not None:
        if not isinstance(signal, dict) or set(signal) - {'entry', 'exit', 'mode', 'short_entry', 'short_exit'}:
            raise ValueError('signal requires entry, optional exit, optional short_entry / short_exit and mode')
        mode = signal.get('mode', 'state')
        if mode not in ('state', 'event'):
            raise ValueError('signal mode must be state or event')
        for role in ('entry', 'exit', 'short_entry', 'short_exit'):
            value = signal.get(role)
            if value is None and role != 'entry':
                continue
            if value not in outputs or outputs[value] != 'bool':
                raise ValueError(f'signal {role} must reference a condition block')
        if mode == 'event' and not signal.get('exit'):
            raise ValueError('event signals need an exit condition')
        if mode == 'event' and bool(signal.get('short_entry')) != bool(signal.get('short_exit')):
            raise ValueError('event signals with a short side need both short_entry and short_exit')
        if mode == 'state' and signal.get('short_exit'):
            raise ValueError('state signals are short while short_entry holds; short_exit applies to event mode')
        result['signal'] = {'entry': signal['entry'], 'mode': mode,
                            **{role: signal[role] for role in ('exit', 'short_entry', 'short_exit') if signal.get(role)}}
    score = pipeline.get('score')
    if score is not None:
        if score not in outputs or outputs[score] != 'series' or score in FIELDS:
            raise ValueError('score must reference a numeric block')
        result['score'] = score
    return result


def cross_symbols(pipeline: Mapping[str, Any]) -> set:
    return {block['params']['symbol'] for block in pipeline['blocks'] if BLOCKS[block['op']].category == 'cross'}


def max_window(pipeline: Mapping[str, Any]) -> int:
    return max([1] + [int(value) for block in pipeline['blocks'] for name, value in block['params'].items() if name in ('window', 'span', 'periods')])


def evaluate(pipeline: Mapping[str, Any], frame: pd.DataFrame, panel: Optional[Mapping[str, pd.DataFrame]] = None) -> pd.DataFrame:
    """Evaluate a validated pipeline on one instrument. Returns block columns plus `position` (1 long, 0 flat, −1 short)."""
    values: Dict[str, pd.Series] = {name: frame[name].astype(float) for name in FIELDS if name in frame}
    for spec in pipeline['blocks']:
        block, params = BLOCKS[spec['op']], dict(spec['params'])
        if block.category == 'logic' and spec['op'] in ('all', 'any'):
            stack = pd.concat([values[name].fillna(False).astype(bool) for name in params['inputs']], axis=1)
            values[spec['id']] = stack.all(axis=1) if spec['op'] == 'all' else stack.any(axis=1)
            continue
        if block.category == 'company':
            company = (panel or {}).get(COMPANY_KEY)
            if company is None:
                raise ValueError(f'block "{spec["id"]}" needs company data (fundamentals/events); it loads automatically in the research lab and backtests')
            if spec['op'] in ('fundamental', 'options_metric', 'news_metric'):
                prefix = {'fundamental': 'fa', 'options_metric': 'om', 'news_metric': 'nw'}[spec['op']]
                values[spec['id']] = company[f"{prefix}:{params['metric']}"].reindex(frame.index).astype(float)
            else:
                since = company[f"ev:{params['event']}"].reindex(frame.index).astype(float)
                values[spec['id']] = since if spec['op'] == 'days_since_event' else (since <= params['sessions']) & since.notna()
            if block.output == 'series':
                values[spec['id']] = values[spec['id']].replace([np.inf, -np.inf], np.nan)
            continue
        x = values[spec.get('input', 'close')]
        if block.category == 'cross':
            other_frame = (panel or {}).get(params.pop('symbol'))
            if other_frame is None:
                raise ValueError(f'block "{spec["id"]}" needs data for its other instrument')
            other = other_frame[params.pop('field')].astype(float)
            if spec['op'] == 'external':
                # Carry the latest known value onto these dates (e.g. monthly macro data on daily bars).
                other = other.reindex(other.index.union(x.index)).ffill().reindex(x.index)
            else:
                other = other.reindex(x.index)
            values[spec['id']] = block.fn(x, other, **params)
        elif any(p.name == 'other' for p in block.params):
            other = values[params['other']] if 'other' in params else pd.Series(params['value'], index=x.index)
            values[spec['id']] = block.fn(x, other)
        else:
            values[spec['id']] = block.fn(x, **params)
        if block.output == 'series':
            values[spec['id']] = values[spec['id']].replace([np.inf, -np.inf], np.nan)
    out = pd.DataFrame(values, index=frame.index)
    out['position'] = positions(pipeline, out)
    return out


def positions(pipeline: Mapping[str, Any], values: pd.DataFrame) -> pd.Series:
    signal = pipeline.get('signal')
    if not signal:
        return pd.Series(np.nan, index=values.index)
    entry = values[signal['entry']].fillna(False).astype(bool)
    short = values[signal['short_entry']].fillna(False).astype(bool) if signal.get('short_entry') else None
    if signal['mode'] == 'state':
        # Long while entry holds, short while short_entry holds (long wins a tie), flat otherwise.
        result = entry.astype(float) if short is None else entry.astype(float).where(entry, -short.astype(float))
    elif short is not None:
        leave, cover = values[signal['exit']].fillna(False).astype(bool).to_numpy(), values[signal['short_exit']].fillna(False).astype(bool).to_numpy()
        state, held = [], 0.0
        for enter, leave_now, sell, cover_now in zip(entry.to_numpy(), leave, short.to_numpy(), cover):
            if (held > 0 and leave_now) or (held < 0 and cover_now):
                held = 0.0
            if held == 0.0:
                held = 1.0 if enter else -1.0 if sell else 0.0
            state.append(held)
        result = pd.Series(state, index=values.index)
    else:
        from quanterm import native
        exit_ = values[signal['exit']].fillna(False).astype(bool)
        result = pd.Series(native.event_positions(entry.to_numpy(), exit_.to_numpy()), index=values.index)
    # Positions are undefined until every referenced block has warmed up.
    warm = pd.Series(True, index=values.index)
    for spec in pipeline['blocks']:
        if BLOCKS[spec['op']].output == 'series':
            warm &= values[spec['id']].notna().cummax()
    return result.where(warm)


def company_needs(pipeline: Mapping[str, Any]) -> Dict[str, set]:
    """Company data a pipeline reads: {'metrics', 'events', 'options'} sets (empty when none)."""
    need: Dict[str, set] = {'metrics': set(), 'events': set(), 'options': set(), 'news': set()}
    for spec in pipeline.get('blocks', []):
        if spec['op'] == 'fundamental':
            need['metrics'].add(spec['params']['metric'])
        elif spec['op'] == 'options_metric':
            need['options'].add(spec['params']['metric'])
        elif spec['op'] == 'news_metric':
            need['news'].add(spec['params']['metric'])
        elif spec['op'] in ('days_since_event', 'event_window'):
            need['events'].add(spec['params']['event'])
    return need
