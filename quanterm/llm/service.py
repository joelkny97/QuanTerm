"""The assistant service: the orchestrated LangGraph assistant (``agent/``) over QuanTerm's data, plus status, retrieval and ingest.

The model only writes prose from facts the flow gathered in code; it never picks tools, never does arithmetic and is
called at temperature 0 with a capped output length (see ``guardrails.py``).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .config import LlmConfig, chat_model, embeddings
from .vectors import VectorIndex

MAX_OUTPUT_TOKENS = 900


class LlmService:
    def __init__(self, store: Any, *, config: Optional[LlmConfig] = None, llm: Any = None, embedder: Any = None,
                 index: Optional[VectorIndex] = None, analyst: Any = None) -> None:
        self.store = store
        self.config = config or LlmConfig.from_env()
        self._llm = llm
        self._injected = llm is not None
        self._embedder = embedder
        self._analyst = analyst
        self.index = index if index is not None else VectorIndex(store, model=self.config.embed_model, dim=self.config.embed_dim)

    # Lazily built so constructing the service never reaches the endpoint.
    def llm(self) -> Any:
        if self._llm is None:
            limit = {'num_predict': MAX_OUTPUT_TOKENS} if self.config.provider == 'ollama' else {'max_tokens': MAX_OUTPUT_TOKENS}
            self._llm = chat_model(self.config, temperature=0, **limit)
        return self._llm

    def analysis_llm(self) -> Any:
        """The same model at a higher temperature, for drafts that interpret the facts (the final answer stays at 0)."""
        if getattr(self, '_analysis_llm', None) is None:
            limit = {'num_predict': MAX_OUTPUT_TOKENS} if self.config.provider == 'ollama' else {'max_tokens': MAX_OUTPUT_TOKENS}
            self._analysis_llm = self._llm if self._llm is not None and getattr(self, '_injected', False) else chat_model(self.config, temperature=self.config.analysis_temperature, **limit)
        return self._analysis_llm

    def embedder(self) -> Any:
        if self._embedder is None:
            self._embedder = embeddings(self.config)
        return self._embedder

    def search(self, query: str, *, k: int = 6, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        query = (query or '').strip()
        if not query:
            raise ValueError('query must not be empty')
        return self.index.search(self.embedder().embed_query(query), k=k, kind=kind)

    def analyst(self, variant: str = 'orchestrated') -> Any:
        """The assistant implementation for a variant (A/B mode, ``variants.py``), each built once. Retrieval is best-effort
        (an empty index or a down embedder just means no documents)."""
        if self._analyst is not None and not isinstance(self._analyst, dict):
            return self._analyst  # injected (tests)
        built = self._analyst = self._analyst or {}
        if variant not in built:
            meta = {'provider': self.config.provider, 'model': self.config.chat_model}
            retrieve = lambda query, k: self.search(query, k=k)
            if variant == 'single':
                from .single import SingleGraph
                built[variant] = SingleGraph(self.store, self.llm, retrieve=retrieve, tracer=self.tracer(), trace_meta=meta)
            else:
                from .agent.graph import Orchestrator
                try:
                    from .agent.memory import checkpointer
                    saver = checkpointer(self.store)
                except ImportError:
                    saver = None  # conversations need langgraph-checkpoint-sqlite (or -postgres); single questions still work
                built[variant] = Orchestrator(self.store, self.llm, profile=self.config.profile, retrieve=retrieve, tracer=self.tracer(), trace_meta=meta,
                                              checkpointer=saver, creative=self.analysis_llm, drafts=self.config.drafts,
                                              temperature=self.config.analysis_temperature)
        return built[variant]

    def settings(self) -> Any:
        if getattr(self, '_settings', None) is None:
            from .variants import AssistantSettings
            self._settings = AssistantSettings(self.store)
        return self._settings

    def choose(self, key: str) -> str:
        """The variant for a conversation or question id (A/B mode); 'orchestrated' unless the mode says otherwise."""
        return self.settings().choose(key)

    def tracer(self) -> Any:
        """Langfuse tracing (off until an administrator turns it on in the admin console)."""
        if getattr(self, '_tracer', None) is None:
            from quanterm.tracing.langfuse import Tracer
            from quanterm.tracing.settings import TracingSettings
            self._tracer = Tracer(TracingSettings(self.store))
        return self._tracer

    def chat(self, prompt: str, *, symbol: Optional[str] = None, mode: Optional[str] = None, refs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """One message through the guarded flow, synchronously (the UI uses the background ``Analyses`` runner instead)."""
        prompt = (prompt or '').strip()
        if not prompt:
            raise ValueError('message must not be empty')
        result = self.analyst().run(prompt, symbol=symbol, mode=mode, refs=refs)
        return {'answer': result.get('answer', ''), 'intent': result.get('intent'), 'sources': _cite(result.get('sources') or []),
                'steps': result.get('trace', []), 'notes': result.get('notes', []), 'guard': result.get('guard', {}), 'issues': result.get('issues', []),
                'tool_calls': [{'tool': name, 'input': {'symbol': result.get('symbol')}} for name in (result.get('facts') or {})], 'model': self.config.chat_model}

    def status(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {'provider': self.config.provider, 'embed_provider': self.config.embed_provider,
                                'base_url': self.config.base_url, 'chat_model': self.config.chat_model,
                                'embed_model': self.config.embed_model, 'embed_dim': self.config.embed_dim, 'profile': self.config.profile,
                                'authenticated': False, 'reachable': False, 'models': [], 'chat_ready': False, 'embed_ready': False}
        try:
            info['vectors'] = self.index.count()
        except Exception:
            info['vectors'] = 0
        if self.config.provider == 'anthropic':
            # fastembed runs locally, so embeddings are always ready once the package is installed.
            info['embed_ready'] = self.config.embed_provider == 'fastembed'
            try:
                import anthropic
                anthropic.Anthropic().models.list(limit=1)  # validates the key/profile with a free call
                info.update(reachable=True, chat_ready=True, authenticated=True)
            except Exception:
                info['error'] = 'Set ANTHROPIC_API_KEY in the API environment (or run `ant auth login`) and restart the API.'
            return info
        info['authenticated'] = bool(self.config.api_key)
        try:
            import ollama
            client = ollama.Client(host=self.config.base_url, headers=self.config.headers() or None)
            models = [m.get('model') or m.get('name') for m in (client.list().get('models') or [])]
            info.update(reachable=True, models=sorted(filter(None, models)))
            present = {str(m).split(':')[0] for m in info['models']}
            info['chat_ready'] = self.config.chat_model.split(':')[0] in present
            info['embed_ready'] = (self.config.embed_provider == 'fastembed') or (self.config.embed_model.split(':')[0] in present)
        except Exception as exc:
            info['error'] = str(exc)[:200]
        return info


def _cite(sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{'n': source.get('n'), 'kind': source.get('kind'), 'score': source.get('score'), 'title': source.get('title') or (source.get('text') or '')[:120],
             'source': source.get('source'), 'url': source.get('url'), 'published_at': source.get('published_at')} for source in sources]
