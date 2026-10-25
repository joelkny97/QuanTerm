"""The assistant service: retrieval-augmented, tool-calling chat over QuanTerm's data."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .config import LlmConfig, chat_model, embeddings
from .prompts import SYSTEM, format_context
from .tools import build_tools
from .vectors import VectorIndex

MAX_ITERATIONS = 6


class LlmService:
    def __init__(self, store: Any, *, config: Optional[LlmConfig] = None, llm: Any = None, embedder: Any = None,
                 tools: Optional[List[Any]] = None, index: Optional[VectorIndex] = None, snapshot: Any = None) -> None:
        self.store = store
        self.config = config or LlmConfig.from_env()
        self._llm = llm
        self._embedder = embedder
        self._tools = tools
        self._snapshot = snapshot
        self.index = index if index is not None else VectorIndex(store, model=self.config.embed_model, dim=self.config.embed_dim)

    # Lazily built so constructing the service never reaches the endpoint.
    def llm(self) -> Any:
        if self._llm is None:
            self._llm = chat_model(self.config)
        return self._llm

    def embedder(self) -> Any:
        if self._embedder is None:
            self._embedder = embeddings(self.config)
        return self._embedder

    def tools(self) -> List[Any]:
        if self._tools is None:
            self._tools = build_tools(self.store)
        return self._tools

    def search(self, query: str, *, k: int = 6, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        query = (query or '').strip()
        if not query:
            raise ValueError('query must not be empty')
        return self.index.search(self.embedder().embed_query(query), k=k, kind=kind)

    def snapshot(self, symbol: Optional[str]) -> str:
        """Price and valuation lines for the focus ticker, so small local models see the numbers even when they skip tool calls."""
        if not symbol:
            return '(no focus ticker)'
        if self._snapshot is not None:
            return self._snapshot(symbol)
        from .market import snapshot
        return snapshot(symbol) or f'(no price or fundamentals data could be loaded for {symbol})'

    def chat(self, prompt: str, *, symbol: Optional[str] = None, k: int = 6) -> Dict[str, Any]:
        prompt = (prompt or '').strip()
        if not prompt:
            raise ValueError('message must not be empty')
        from langchain.agents import AgentExecutor, create_tool_calling_agent
        from langchain_core.prompts import ChatPromptTemplate

        retrieval_query = f'{symbol} {prompt}' if symbol else prompt
        try:
            sources = self.index.search(self.embedder().embed_query(retrieval_query), k=k)
        except Exception:
            sources = []  # retrieval is best-effort; the tools still work without it

        template = ChatPromptTemplate.from_messages([('system', SYSTEM), ('human', '{input}'), ('placeholder', '{agent_scratchpad}')])
        agent = create_tool_calling_agent(self.llm(), self.tools(), template)
        executor = AgentExecutor(agent=agent, tools=self.tools(), max_iterations=MAX_ITERATIONS,
                                 handle_parsing_errors=True, return_intermediate_steps=True)
        user_input = f'[focus ticker: {symbol}] {prompt}' if symbol else prompt
        result = executor.invoke({'input': user_input, 'context': format_context(sources), 'snapshot': self.snapshot(symbol)})
        calls = [{'tool': action.tool, 'input': action.tool_input} for action, _ in result.get('intermediate_steps', [])]
        return {'answer': result.get('output', ''), 'sources': _cite(sources), 'tool_calls': calls, 'model': self.config.chat_model}

    def status(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {'provider': self.config.provider, 'embed_provider': self.config.embed_provider,
                                'base_url': self.config.base_url, 'chat_model': self.config.chat_model,
                                'embed_model': self.config.embed_model, 'embed_dim': self.config.embed_dim,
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
    out = []
    for source in sources:
        meta = source.get('meta') or {}
        out.append({'kind': source.get('kind'), 'score': source.get('score'), 'title': meta.get('title') or source.get('text', '')[:120],
                    'source': meta.get('source'), 'url': meta.get('url') or source.get('ref'), 'published_at': meta.get('published_at')})
    return out
