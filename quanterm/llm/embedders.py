"""Local CPU embeddings via fastembed (ONNX, no GPU, no torch).

Anthropic has no embeddings endpoint, so when chatting with Claude the RAG layer embeds
text with a small local model. The model is downloaded once to the huggingface cache on
first use and then runs entirely on CPU.
"""
from __future__ import annotations

from typing import List, Optional


class FastEmbedEmbedder:
    def __init__(self, model_name: str = 'BAAI/bge-small-en-v1.5') -> None:
        self.model_name = model_name
        self._model = None

    def _embedder(self):
        if self._model is None:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(model_name=self.model_name)
        return self._model

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [vector.tolist() for vector in self._embedder().embed(list(texts))]

    def embed_query(self, text: str) -> List[float]:
        return next(iter(self._embedder().query_embed(text))).tolist()
