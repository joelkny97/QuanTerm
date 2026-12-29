"""Stage ``hypothesis``: turn screened features into testable strategy hypotheses.

One transparent template: normalize the feature with a rolling z-score (``window``) and
trade its extremes. The in-sample IC's sign sets the direction:
- negative IC → **contrarian**: long when the feature is unusually low (z < −entry), exit
  when it recovers past −exit; short the mirror image when shorting is allowed;
- positive IC → **trend**: long when unusually high (z > entry), exit below exit.

Each hypothesis compiles to a standard ``pipeline`` strategy definition (validated by
``StrategyBuilder``), so it runs in the backtester and as a live signal unchanged. One
candidate per selected feature; the agent may pick among them (choices only), otherwise the
strongest in-sample feature wins.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Mapping

from .stages import FAILED, PASSED, StageContext, StageOutcome

DEFAULTS = {'window': 60, 'entry': 1.0, 'exit': 0.0}
FIELDS = {'open', 'high', 'low', 'close', 'volume'}


def _prefixed(pipeline: Mapping[str, Any]) -> tuple[List[Dict[str, Any]], str]:
    """The feature's blocks with ids prefixed ``f_`` (references remapped), and its score block id."""
    ids = {block['id'] for block in pipeline['blocks']}
    rename = lambda name: f'f_{name}' if name in ids else name
    out = []
    for block in deepcopy(pipeline['blocks']):
        block['id'] = rename(block['id'])
        if 'input' in block:
            block['input'] = rename(block['input'])
        params = block.get('params') or {}
        if isinstance(params.get('other'), str):
            params['other'] = rename(params['other'])
        if isinstance(params.get('inputs'), list):
            params['inputs'] = [rename(item) for item in params['inputs']]
        out.append(block)
    return out, rename(pipeline['score'])


def compile_definition(pipeline: Mapping[str, Any], direction: str, params: Mapping[str, Any], *, allow_short: bool = False) -> Dict[str, Any]:
    if direction not in ('contrarian', 'trend'):
        raise ValueError('direction must be contrarian or trend')
    window, entry, leave = int(params['window']), float(params['entry']), float(params['exit'])
    blocks, score = _prefixed(pipeline)
    blocks.append({'id': 'fz', 'op': 'zscore', 'input': score, 'params': {'window': window}})
    low, high = ('lt', 'gt') if direction == 'contrarian' else ('gt', 'lt')
    sign = -1 if direction == 'contrarian' else 1
    blocks += [{'id': 'long_in', 'op': low, 'input': 'fz', 'params': {'value': sign * entry}},
               {'id': 'long_out', 'op': high, 'input': 'fz', 'params': {'value': sign * leave}}]
    signal: Dict[str, Any] = {'entry': 'long_in', 'exit': 'long_out', 'mode': 'event'}
    if allow_short:
        blocks += [{'id': 'short_in', 'op': high, 'input': 'fz', 'params': {'value': -sign * entry}},
                   {'id': 'short_out', 'op': low, 'input': 'fz', 'params': {'value': -sign * leave}}]
        signal.update(short_entry='short_in', short_exit='short_out')
    from quanterm.strategies.builder import StrategyBuilder
    return StrategyBuilder.from_definition({'kind': 'pipeline', 'blocks': blocks, 'signal': signal}).definition()


def candidates(selected: List[Dict[str, Any]], styles: Mapping[str, str]) -> List[Dict[str, Any]]:
    dominant = max(set(styles.values()), key=list(styles.values()).count) if styles else 'none'
    out = []
    for index, feature in enumerate(selected):
        direction = 'contrarian' if feature['ic'] < 0 else 'trend'
        fits = (direction == 'contrarian' and dominant == 'mean_reversion') or (direction == 'trend' and dominant == 'momentum')
        out.append({'id': f'h{index + 1}', 'feature': feature['name'], 'label': feature['label'], 'universe': feature['universe'],
                    'direction': direction, 'ic': feature['ic'], 't': feature['t'], 'style_fit': fits,
                    'statement': f"{'Fade' if direction == 'contrarian' else 'Follow'} extremes of {feature['label'].lower()} "
                                 f"(in-sample IC {feature['ic']:+.3f}, t {feature['t']:+.1f}; dominant style {dominant})"})
    return out


def hypothesis(context: StageContext) -> StageOutcome:
    built = context.outputs['feature_build']
    options = candidates(built['selected'], context.outputs['stat_gate']['styles'])
    if not options:
        return StageOutcome(FAILED, 'no screened feature to build a hypothesis from')
    chosen, rationale, chooser = options[0], 'strongest in-sample feature (rule)', 'rule'
    if context.agents is not None:
        picked = context.agents.choose_hypothesis(options, context)
        if picked:
            chosen = next(item for item in options if item['id'] == picked['choice'])
            rationale, chooser = picked['rationale'], 'model'
    feature = next(item for item in built['selected'] if item['name'] == chosen['feature'])
    definition = compile_definition(feature['pipeline'], chosen['direction'], DEFAULTS, allow_short=bool(context.config['allow_short']))
    output = {'candidates': options, 'chosen': chosen['id'], 'rationale': rationale, 'chooser': chooser, 'feature': chosen['feature'],
              'direction': chosen['direction'], 'pipeline': feature['pipeline'], 'defaults': dict(DEFAULTS), 'definition': definition}
    return StageOutcome(PASSED, f"{chosen['statement']} — chosen by {chooser}", output=output)
