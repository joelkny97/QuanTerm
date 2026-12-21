"""The AutoQuant run record: the single typed document a run produces and persists.

Job status/progress live in the shared ``jobs`` table (``quanterm.storage.jobs``);
this record is the run's result, saved through ``ResultStore`` like other job kinds.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

PENDING, RUNNING = 'pending', 'running'


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class StageState:
    name: str
    gate: bool
    status: str = PENDING
    summary: str = ''
    artifacts: Tuple[str, ...] = ()
    started_at: Optional[str] = None
    ended_at: Optional[str] = None


@dataclass
class AutoQuantRun:
    request: str
    universe: List[str]
    as_of: str
    config: Dict[str, Any]
    stages: List[StageState]
    status: str = RUNNING  # running → passed | rejected | failed | error | cancelled
    summary: str = ''
    started_at: str = field(default_factory=now)
    ended_at: Optional[str] = None
    run_id: str = ''  # names the run's artifact folder and sandbox folder
    artifacts: List[Dict[str, Any]] = field(default_factory=list)  # handle metadata only, never values
    sandbox: Dict[str, Any] = field(default_factory=dict)  # {'runtime', 'used', 'cells'}
    agents: List[Dict[str, Any]] = field(default_factory=list)  # per agent call: model used or fallback, tokens, notes
    budget: Dict[str, Any] = field(default_factory=dict)  # model/tool calls used against the run's limits
    candidate: Optional[Dict[str, Any]] = None  # the passing candidate's summary (id, mode, weights, key metrics)
    knowledge: Dict[str, Any] = field(default_factory=dict)  # instruction mapping matched, retrieval mode, knowledge fingerprint
    version: int = 4  # bump when the record shape changes (v2: run_id, artifacts, sandbox; v3: agents, budget, candidate; v4: knowledge)

    def stage(self, name: str) -> StageState:
        return next(state for state in self.stages if state.name == name)

    def to_dict(self) -> Dict[str, Any]:
        record = asdict(self)
        for state in record['stages']:
            state['artifacts'] = list(state['artifacts'])
        return record
