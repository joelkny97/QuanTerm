"""AutoQuant: a background service that automates research, computation and signal generation.

It orchestrates QuanTerm's existing deterministic tools through a gated LangGraph pipeline —
data pull → QC gate → statistical gate → feature gate → hypothesis → solver → backtest gate →
signal generation — with bounded, guarded, optional model agents making choices from
allowlists. It never computes numbers with a model. See docs/autoquant/README.md.
"""
from .artifacts import ArtifactHandle, ArtifactStore
from .config import AutoQuantConfig, validate_request
from .context import BuiltContext, ContextBroker, ContextError, GuardedLLMProvider
from .sandbox import Sandbox, SandboxError, SandboxManager
from .service import AutoQuantService
from .stages import PIPELINE, STAGES, Stage, StageContext, StageOutcome, with_stage

__all__ = ['ArtifactHandle', 'ArtifactStore', 'AutoQuantConfig', 'AutoQuantService', 'BuiltContext', 'ContextBroker', 'ContextError',
           'GuardedLLMProvider', 'PIPELINE', 'STAGES', 'Sandbox', 'SandboxError', 'SandboxManager', 'Stage', 'StageContext', 'StageOutcome',
           'validate_request', 'with_stage']
