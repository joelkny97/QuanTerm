"""The ordered AutoQuant pipeline: stage contract and the Phase 1 stub stages.

A *gate* stage that fails stops the run; every later stage is marked skipped.
Phase 1 stages are deliberate no-op stubs so the run harness (queueing, progress,
persistence, tracing) can be proven before any research logic exists. Later
phases replace a stub by registering a real ``Stage`` with the same name.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

if TYPE_CHECKING:  # pragma: no cover
    from .artifacts import ArtifactStore
    from .context import ContextBroker
    from .sandbox import Sandbox

PASSED, FAILED, SKIPPED = 'passed', 'failed', 'skipped'
ERROR = 'error'  # set by the orchestrator when a stage raises; stages themselves return passed/failed/skipped

# (name, is_gate) in execution order; see docs/autoquant/README.md for what each stage does.
# Feature screening is a gate (no feature with in-sample signal is a research verdict), and the
# optimizer runs before the backtest gate so the gate judges the tuned candidate on held-out data.
PIPELINE: Tuple[Tuple[str, bool], ...] = (
    ('data_pull', False),
    ('qc_gate', True),
    ('stat_gate', True),
    ('feature_build', True),
    ('hypothesis', False),
    ('optimize', False),
    ('backtest_gate', True),
    ('signal_gen', False),
)


@dataclass
class StageContext:
    """What a stage may read. ``outputs`` holds earlier stages' typed results by stage name.

    ``artifacts`` is the run's artifact store (data by handle); ``sandbox()`` opens the run's
    Jupyter sandbox on first use (never for runs that don't need one); ``broker()`` builds
    model contexts within the run's ``max_context_tokens`` budget.
    """

    request: str
    universe: List[str]
    as_of: str
    config: Dict[str, Any]
    store: Any = None
    outputs: Dict[str, Any] = field(default_factory=dict)
    run_id: str = ''
    artifacts: Optional['ArtifactStore'] = None
    open_sandbox: Optional[Callable[[], 'Sandbox']] = field(default=None, repr=False)
    agents: Any = field(default=None, repr=False)  # the run's AgentGateway: bounded, guarded, optional model choices
    knowledge: Any = field(default=None, repr=False)  # the run's KnowledgeBase: rules and mappings retrieved for agents

    def sandbox(self) -> 'Sandbox':
        if self.open_sandbox is None:
            raise RuntimeError('this run has no sandbox available')
        return self.open_sandbox()

    def broker(self, **options: Any) -> 'ContextBroker':
        from .context import ContextBroker
        return ContextBroker(budget_tokens=int(self.config.get('max_context_tokens', 4000)), artifacts=self.artifacts, **options)


@dataclass(frozen=True)
class StageOutcome:
    status: str
    summary: str
    output: Optional[Dict[str, Any]] = None
    artifacts: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in (PASSED, FAILED, SKIPPED, ERROR):
            raise ValueError(f'unknown stage status: {self.status}')


@dataclass(frozen=True)
class Stage:
    name: str
    gate: bool
    run: Callable[[StageContext], StageOutcome]


def _stub(name: str) -> Callable[[StageContext], StageOutcome]:
    def run(context: StageContext) -> StageOutcome:
        return StageOutcome(PASSED, f'{name}: not implemented yet (Phase 1 stub); {len(context.universe)} symbol(s) in scope')
    return run


STAGES: Tuple[Stage, ...] = tuple(Stage(name, gate, _stub(name)) for name, gate in PIPELINE)


def with_stage(stages: Tuple[Stage, ...], replacement: Stage) -> Tuple[Stage, ...]:
    """Return ``stages`` with the same-named stage replaced (how later phases plug in real stages)."""
    if replacement.name not in {stage.name for stage in stages}:
        raise ValueError(f'unknown stage: {replacement.name}')
    return tuple(replacement if stage.name == replacement.name else stage for stage in stages)
