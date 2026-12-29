"""Stage ``signal_gen``: record the validated candidate and, in paper mode, arm its signals.

Signals are armed through the existing ``LiveSignals`` engine (one armed strategy per weighted
symbol, its portfolio weight as ``max_weight``), so they are evaluated after every session by
the existing ``quanterm.evaluate_signals`` beat task, exactly like hand-made ones. Each armed
record is tagged with the AutoQuant run and candidate it came from.

The run's mode is capped by the deployment (``control.effective_mode``): with the default
``shadow`` nothing is armed and the candidate waits for a human promotion. The explanation is
written from code (every number from the stages); the explainer agent may rephrase it, but its
prose is dropped if it contains any number absent from the evidence.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional

from .control import effective_mode
from .stages import PASSED, StageContext, StageOutcome

Arm = Callable[[Dict[str, Any]], Dict[str, Any]]


def default_arm(store: Any) -> Arm:
    def arm(payload: Dict[str, Any]) -> Dict[str, Any]:
        from quanterm.live.signals import LiveSignals
        return LiveSignals(store).arm(payload)
    return arm


def arm_candidate(store: Any, candidate: Mapping[str, Any], arm: Arm) -> List[str]:
    """Arm one paper signal per weighted symbol; returns the armed record ids."""
    from quanterm.live.signals import SignalStore
    signals = SignalStore(store)
    ids = []
    for symbol, weight in candidate['weights'].items():
        if weight <= 0:
            continue
        armed = arm({'symbol': symbol, 'strategy_definition': candidate['definition'], 'max_weight': round(float(weight), 6),
                     'allow_short': bool(candidate.get('allow_short', False)), 'name': f"AutoQuant · {candidate['feature']} · {symbol}"[:80]})
        record = signals.get(armed['id'])
        record['source'] = {'kind': 'autoquant', 'run_id': candidate['run_id'], 'candidate_id': candidate.get('id')}
        signals.save(record)
        ids.append(armed['id'])
    return ids


def pause_signals(store: Any, ids: List[str]) -> None:
    from quanterm.live.signals import LiveSignals
    live = LiveSignals(store)
    for key in ids:
        try:
            live.set_status(key, 'paused')
        except KeyError:
            continue


def explanation(context: StageContext) -> str:
    out = context.outputs
    hyp, opt, gate = out['hypothesis'], out['optimize'], out['backtest_gate']
    weights = ', '.join(f'{symbol} {weight:.0%}' for symbol, weight in opt['weights'].items())
    return (f"Hypothesis: {next(c['statement'] for c in hyp['candidates'] if c['id'] == hyp['chosen'])}. "
            f"The solver chose {opt['best_params']} (in-sample {opt['objective']} {opt['best_value']:.2f} after {opt['evaluations']} evaluations), "
            f"weighted {weights}. Out of sample it earned a Sharpe of {gate['oos_sharpe']:.2f} over {gate['oos_days']} sessions with "
            f"{gate['oos_trades']} fills, stayed positive at twice the costs ({gate['cost_2x_oos_sharpe']:.2f}), and its deflated Sharpe "
            f"over {gate['trials']} trials is {gate['deflated_sharpe']:.3f}. Risks: one template, daily bars, history from "
            f"{out['data_pull']['start']}; past performance does not guarantee future results.")


def signal_gen(arm: Optional[Callable[[Any], Arm]] = None) -> Callable[[StageContext], StageOutcome]:
    def run(context: StageContext) -> StageOutcome:
        opt, hyp, gate = context.outputs['optimize'], context.outputs['hypothesis'], context.outputs['backtest_gate']
        text = explanation(context)
        model_text = None
        if context.agents is not None:
            model_text = context.agents.explain({'summary': text, 'gate': {k: gate[k] for k in ('oos_sharpe', 'is_sharpe', 'oos_trades', 'deflated_sharpe', 'trials')},
                                                 'params': opt['best_params'], 'weights': opt['weights'], 'feature': hyp['feature']})
        mode = effective_mode(str(context.config.get('mode', 'shadow')))
        candidate = {'run_id': context.run_id, 'request': context.request, 'feature': hyp['feature'], 'direction': hyp['direction'],
                     'params': opt['best_params'], 'definition': opt['definition'], 'weights': opt['weights'], 'allow_short': bool(context.config['allow_short']),
                     'metrics': {k: gate[k] for k in ('oos_sharpe', 'is_sharpe', 'oos_trades', 'cost_2x_oos_sharpe', 'deflated_sharpe', 'trials')},
                     'explanation': text, 'model_explanation': model_text}
        output: Dict[str, Any] = {'mode': mode, 'requested_mode': context.config.get('mode', 'shadow'), 'explanation': text,
                                  'model_explanation': model_text, 'candidate': candidate, 'signals': []}
        if context.store is None:
            return StageOutcome(PASSED, f'candidate ready ({mode}); not persisted (no store)', output=output)
        from .promote import CandidateStore
        candidates = CandidateStore(context.store)
        record = candidates.create(context.run_id, candidate, mode)
        output['candidate_id'] = record['id']
        if mode == 'paper':
            ids = arm_candidate(context.store, record, (arm or default_arm)(context.store))
            candidates.attach_signals(record['id'], ids)
            output['signals'] = ids
            return StageOutcome(PASSED, f"armed {len(ids)} paper signal(s) for candidate {record['id'][:8]}", output=output)
        note = '' if mode == output['requested_mode'] else f" (requested {output['requested_mode']}; capped by QUANTERM_AUTOQUANT_MODE)"
        return StageOutcome(PASSED, f"shadow candidate {record['id'][:8]} recorded; promote it to arm paper signals{note}", output=output)
    return run
