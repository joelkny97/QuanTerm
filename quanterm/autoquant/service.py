"""The AutoQuant orchestrator: runs the gated LangGraph pipeline for one run and returns its record.

``run(params, progress, store)`` is the ``JobKind.run`` signature used by
``quanterm.tasks.worker.execute``. Per run it creates the ``run_id``, the artifact store, the
lazily opened sandbox, the agent gateway (model resolved on first use) and the trace, then
executes the stages through ``graph.run``. Before every stage it checks for a cooperative
cancel request (``control.CancelRegistry``).

Run status:
- ``passed``    every stage passed (or was skipped by design)
- ``rejected``  a gate stage failed: a research verdict, the idea did not survive
- ``failed``    a work stage failed: the work could not be completed
- ``error``     a stage raised: a bug or infrastructure fault (details in the worker logs)
- ``cancelled`` the owner cancelled the run; it stopped at a stage boundary
Any status other than ``passed`` stops the run; later stages are marked skipped.
"""
from __future__ import annotations

import logging
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional
from uuid import uuid4

from . import graph
from .agents import AgentGateway
from .artifacts import ArtifactStore
from .llm import default_provider
from .run import RUNNING, AutoQuantRun, StageState, now
from .sandbox import Sandbox, SandboxManager
from .stages import ERROR, FAILED, PASSED, SKIPPED, Stage, StageContext, StageOutcome
from .tracing import RunTrace

log = logging.getLogger(__name__)
Progress = Callable[[float, str], None]
SAFE_ERRORS = (ValueError, KeyError, TypeError)


def _safe(exc: BaseException) -> str:
    """Domain validation errors are shown; anything else stays in the worker logs."""
    return str(exc) if isinstance(exc, SAFE_ERRORS) else 'unexpected error; see the worker logs'


def default_stages():
    from .pipeline import default_stages as build
    return build()


def default_knowledge(store: Any) -> Any:
    from .knowledge import KnowledgeBase
    return KnowledgeBase(store)


class AutoQuantService:
    def __init__(self, stages: Optional[Iterable[Stage]] = None, *, trace: Optional[RunTrace] = None, artifact_root: Optional[Path] = None,
                 sandboxes: Optional[SandboxManager] = None, model_factory: Optional[Callable[[Mapping[str, Any]], Any]] = None,
                 notify: Optional[Callable[[Mapping[str, Any]], Any]] = None, knowledge: Optional[Callable[[Any], Any]] = ...) -> None:
        self.stages = tuple(stages) if stages is not None else default_stages()
        names = [stage.name for stage in self.stages]
        if not names or len(set(names)) != len(names):
            raise ValueError('stages must be a non-empty sequence with unique names')
        self._trace = trace
        self._artifact_root = artifact_root
        self._sandboxes = sandboxes
        self._model_factory = model_factory or default_provider
        self._notify = notify
        self._knowledge = default_knowledge if knowledge is ... else knowledge  # store -> KnowledgeBase, or None for none

    def run(self, params: Dict[str, Any], progress: Optional[Progress] = None, store: Any = None) -> Dict[str, Any]:
        progress = progress or (lambda *_: None)
        request = params['request']
        run_id = uuid4().hex
        record = AutoQuantRun(request=request['request'], universe=list(request['universe']), as_of=request['as_of'],
                              config=dict(request['config']), stages=[StageState(stage.name, stage.gate) for stage in self.stages], run_id=run_id)
        artifacts = ArtifactStore(run_id, root=self._artifact_root)
        runtime = str(record.config.get('runtime', 'local'))
        opened: Dict[str, Sandbox] = {}
        teardown = ExitStack()

        def open_sandbox() -> Sandbox:
            """The run's sandbox, acquired on first use and shut down when the run ends."""
            if 'sandbox' not in opened:
                manager = self._sandboxes or SandboxManager(store, runtime=runtime, cell_timeout=float(record.config.get('sandbox_cell_timeout', 1800.0)))
                opened['sandbox'] = teardown.enter_context(manager.session(run_id, artifacts)).open()
            return opened['sandbox']

        context = StageContext(request=record.request, universe=record.universe, as_of=record.as_of, config=record.config, store=store,
                               run_id=run_id, artifacts=artifacts, open_sandbox=open_sandbox)
        if self._knowledge is not None:
            try:
                context.knowledge = self._knowledge(store)
            except Exception:  # a broken knowledge file must not stop research; agents run without references
                log.warning('AutoQuant knowledge unavailable', exc_info=True)
        context.agents = AgentGateway(context, model_factory=self._model_factory)
        cancel_key = request.get('cancel_key')
        registry = None
        if store is not None and cancel_key:
            from .control import CancelRegistry
            registry = CancelRegistry(store)
        trace = self._trace or RunTrace(store)
        total = len(self.stages)

        def step(index: int) -> bool:
            stage = self.stages[index]
            if registry is not None and registry.requested(cancel_key):
                self._cancel(record, stage)
                return True
            state = record.stage(stage.name)
            state.status, state.started_at = RUNNING, now()
            progress(0.9 * index / total, stage.name)  # the worker reports 0.9 'saving' after the run
            with trace.span(f'stage:{stage.name}', input={'gate': stage.gate}) as span:
                outcome = self._execute(stage, context)
                span.update(output={'status': outcome.status, 'summary': outcome.summary}, level='ERROR' if outcome.status in (FAILED, ERROR) else None)
            state.status, state.summary, state.artifacts, state.ended_at = outcome.status, outcome.summary, tuple(outcome.artifacts), now()
            if outcome.output is not None:
                context.outputs[stage.name] = outcome.output
            if outcome.status in (FAILED, ERROR):
                self._stop(record, stage, outcome)
                return True
            return False

        with teardown, trace.span('autoquant', input={'request': record.request, 'universe': record.universe, 'as_of': record.as_of},
                                  metadata={'run_id': run_id, 'stages': [stage.name for stage in self.stages], 'version': record.version}) as root:
            graph.run([stage.name for stage in self.stages], step)
            if record.status == RUNNING:
                record.status, record.summary = PASSED, f'all {total} stages completed'
            record.ended_at = now()
            root.update(output={'status': record.status, 'summary': record.summary})
        sandbox = opened.get('sandbox')
        record.artifacts = [handle.to_dict() for handle in artifacts.list()]
        record.sandbox = {'runtime': runtime, 'used': sandbox is not None, 'cells': sandbox.cells if sandbox is not None else 0}
        record.agents = context.agents.log
        record.knowledge = context.agents.knowledge_summary()
        record.budget = {**context.agents.used, 'max_model_calls': int(record.config.get('max_model_calls', 0)),
                         'max_tool_calls': int(record.config.get('max_tool_calls', 0))}
        final = context.outputs.get('signal_gen')
        if final:
            gate = context.outputs['backtest_gate']
            record.candidate = {'id': final.get('candidate_id'), 'mode': final['mode'], 'feature': final['candidate']['feature'],
                                'direction': final['candidate']['direction'], 'weights': final['candidate']['weights'], 'signals': final['signals'],
                                'oos_sharpe': gate['oos_sharpe'], 'deflated_sharpe': gate['deflated_sharpe']}
        trace.flush()
        result = record.to_dict()
        self._deliver(result)
        return result

    def _deliver(self, result: Dict[str, Any]) -> None:
        try:
            if self._notify is not None:
                self._notify(result)
            else:
                from .notify import notify
                notify(result)
        except Exception:  # notifications never fail a run
            log.warning('AutoQuant notification failed', exc_info=True)

    @staticmethod
    def _execute(stage: Stage, context: StageContext) -> StageOutcome:
        try:
            outcome = stage.run(context)
        except Exception as exc:
            log.exception('AutoQuant stage %s raised', stage.name)
            return StageOutcome(ERROR, f'{stage.name} raised an error: {_safe(exc)}')
        if not isinstance(outcome, StageOutcome):
            log.error('AutoQuant stage %s returned %r instead of a StageOutcome', stage.name, type(outcome).__name__)
            return StageOutcome(ERROR, f'{stage.name} returned an invalid result')
        return outcome

    @staticmethod
    def _skip_rest(record: AutoQuantRun, reason: str) -> None:
        for state in record.stages:
            if state.status == 'pending':
                state.status, state.summary = SKIPPED, reason

    @classmethod
    def _stop(cls, record: AutoQuantRun, stage: Stage, outcome: StageOutcome) -> None:
        if outcome.status == ERROR:
            record.status = 'error'
        else:
            record.status = 'rejected' if stage.gate else 'failed'
        verb = {'error': 'errored at', 'rejected': 'rejected at', 'failed': 'failed at'}[record.status]
        record.summary = f'{verb} {stage.name}: {outcome.summary}'
        cls._skip_rest(record, f'skipped: run stopped at {stage.name}')

    @classmethod
    def _cancel(cls, record: AutoQuantRun, stage: Stage) -> None:
        record.status, record.summary = 'cancelled', f'cancelled by request before {stage.name}'
        cls._skip_rest(record, 'skipped: run cancelled')
