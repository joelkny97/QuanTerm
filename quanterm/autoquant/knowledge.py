"""AutoQuant's knowledge: the workflow's rules and instruction mappings, as retrievable context.

``knowledge.json`` holds two kinds of entry:

- **rules**: how the workflow works and what each agent must respect (gates, freshness,
  allowlists, trials). Each names the agents (``stages``) it is for. ``{config_field}``
  placeholders are filled from the ``AutoQuantConfig`` defaults, so the text never drifts from
  the thresholds the gates use.
- **instruction mappings**: research styles ("mean reversion", "dealer gamma", "value") mapped to
  the feature families and presets that test them, the expected direction and a natural objective.
  ``map_request`` picks one deterministically by keyword.

Every entry becomes one document in the assistant's vector index (``VectorIndex``, kind
``autoquant_knowledge``; ids carry a content hash, so editing an entry re-embeds it and deleted
entries are removed on ``sync``). Agents get the top few documents for their stage through the
context broker's retrieval hook, inside the run's token budget (references are the first thing
dropped when a context is too large). Without an embedder the same documents are ranked by
keyword overlap, so retrieval never depends on a model being reachable.
``QUANTERM_AUTOQUANT_KNOWLEDGE=keyword`` skips embedding in runs entirely (the default, ``auto``,
syncs the index on the first model-using run and uses it from then on).

Each rule's ``probe`` and each mapping's ``examples`` are evaluation cases (``evals.py``): adding
an entry adds its checks.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

log = logging.getLogger(__name__)

KNOWLEDGE_PATH = Path(__file__).with_name('knowledge.json')
KIND = 'autoquant_knowledge'
AGENTS = ('feature_scout', 'hypothesis', 'solver_author', 'explainer')
_WORD = re.compile(r'[a-z0-9]+')
_STOP = frozenset('a an and are as at be by can do for from how in is it of on or the to what when which with'.split())


@dataclass(frozen=True)
class Document:
    id: str        # autoquant:<type>:<entry id>:<content hash>
    type: str      # 'rule' | 'mapping'
    entry: str     # the entry id in knowledge.json
    stages: Tuple[str, ...]
    title: str
    text: str

    @property
    def source(self) -> str:
        return f'{self.type}:{self.entry}'


def _tokens(text: str) -> List[str]:
    return [word for word in _WORD.findall(text.lower()) if word not in _STOP]


def load(path: Path = KNOWLEDGE_PATH) -> Dict[str, Any]:
    data = json.loads(Path(path).read_text())
    validate(data)
    return data


def validate(data: Mapping[str, Any]) -> None:
    """Reject a malformed knowledge file before anything is embedded or evaluated."""
    from .config import UNIVERSES
    from .metrics import BY_NAME
    seen = set()
    for rule in data.get('rules') or []:
        for key in ('id', 'stages', 'title', 'text', 'probe'):
            if not rule.get(key):
                raise ValueError(f'rule {rule.get("id")!r} needs {key}')
        if set(rule['stages']) - set(AGENTS):
            raise ValueError(f'rule {rule["id"]}: stages must be among {", ".join(AGENTS)}')
        if ('rule', rule['id']) in seen:
            raise ValueError(f'duplicate rule id {rule["id"]}')
        seen.add(('rule', rule['id']))
    for mapping in data.get('mappings') or []:
        for key in ('id', 'keywords', 'families', 'presets', 'text', 'examples'):
            if not mapping.get(key):
                raise ValueError(f'mapping {mapping.get("id")!r} needs {key}')
        if set(mapping['families']) - set(UNIVERSES):
            raise ValueError(f'mapping {mapping["id"]}: families must be among {", ".join(UNIVERSES)}')
        unknown = [name for name in mapping['presets'] if name not in BY_NAME]
        if unknown:
            raise ValueError(f'mapping {mapping["id"]}: unknown presets {", ".join(unknown)}')
        if mapping.get('direction') not in (None, 'contrarian', 'trend'):
            raise ValueError(f'mapping {mapping["id"]}: direction must be contrarian, trend or null')
        if ('mapping', mapping['id']) in seen:
            raise ValueError(f'duplicate mapping id {mapping["id"]}')
        seen.add(('mapping', mapping['id']))


def _fill(text: str, defaults: Mapping[str, Any]) -> str:
    return re.sub(r'\{([a-z_]+)\}', lambda match: _format(defaults[match.group(1)]) if match.group(1) in defaults else match.group(0), text)


def _format(value: Any) -> str:
    return f'{value:g}' if isinstance(value, float) else str(value)


def _doc(kind: str, entry: str, stages: Sequence[str], title: str, text: str) -> Document:
    digest = hashlib.sha256(f'{title}\n{text}\n{",".join(stages)}'.encode()).hexdigest()[:10]
    return Document(id=f'autoquant:{kind}:{entry}:{digest}', type=kind, entry=entry, stages=tuple(stages), title=title, text=text)


def documents(data: Optional[Mapping[str, Any]] = None) -> List[Document]:
    from .config import AutoQuantConfig
    data = data if data is not None else load()
    defaults = asdict(AutoQuantConfig())
    out = [_doc('rule', rule['id'], rule['stages'], rule['title'], _fill(rule['text'], defaults)) for rule in data.get('rules') or []]
    for mapping in data.get('mappings') or []:
        direction = f", expected direction {mapping['direction']}" if mapping.get('direction') else ''
        text = (f"Requests about {', '.join(mapping['keywords'][:6])}: screen {' and '.join(mapping['families'])} features "
                f"({', '.join(mapping['presets'])}){direction}; objective {mapping.get('objective') or 'sharpe'}. {mapping['text']}")
        out.append(_doc('mapping', mapping['id'], ('feature_scout', 'hypothesis', 'solver_author'), f"Instruction mapping: {mapping['id'].replace('_', ' ')}", text))
    return out


def fingerprint(docs: Sequence[Document]) -> str:
    return hashlib.sha256('\n'.join(sorted(doc.id for doc in docs)).encode()).hexdigest()[:12]


def _hits(text: str, keyword: str) -> bool:
    return re.search(r'(?<![a-z0-9])' + re.escape(keyword.lower()) + r'(?![a-z0-9])', text) is not None


def map_request(request: str, data: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The instruction mapping whose keywords the request mentions most (ties: file order); None when none match."""
    text = ' '.join(request.lower().split())
    best: Optional[Dict[str, Any]] = None
    best_hits = 0
    for mapping in (data if data is not None else _cached())['mappings']:
        hits = sum(_hits(text, keyword) for keyword in mapping['keywords'])
        if hits > best_hits:
            best, best_hits = mapping, hits
    if best is None:
        return None
    return {key: best.get(key) for key in ('id', 'families', 'presets', 'direction', 'objective', 'text')} | {'hits': best_hits}


@lru_cache(maxsize=1)
def _cached() -> Dict[str, Any]:
    return load()


def guidance(mapping: Optional[Mapping[str, Any]], palette: Optional[Sequence[str]] = None) -> Optional[Dict[str, Any]]:
    """A small, model-safe hint from a mapping (a preference, never a requirement)."""
    if not mapping:
        return None
    prefer = [name for name in mapping['presets'] if palette is None or name in palette]
    return {'style': mapping['id'], 'families': list(mapping['families']), 'prefer': prefer, 'direction': mapping.get('direction'),
            'objective': mapping.get('objective'), 'note': 'a preference from the request wording; the evidence decides'}


class KnowledgeBase:
    """Rules and mappings for one run (or the API): vector retrieval when an embedder works, keyword ranking otherwise."""

    def __init__(self, store: Any = None, *, embedder: Any = ..., llm_config: Any = None, data: Optional[Mapping[str, Any]] = None) -> None:
        self.store = store
        self.data = dict(data) if data is not None else _cached()
        self.docs = documents(self.data)
        self.by_id = {doc.id: doc for doc in self.docs}
        self._embedder = embedder
        self._llm_config = llm_config
        self.mode = 'keyword'
        self.reason = 'not synced yet'
        self._ready = False
        self._index: Any = None

    # Vector index ------------------------------------------------------------------------------
    def _config(self) -> Any:
        if self._llm_config is None:
            from quanterm.llm.config import LlmConfig
            self._llm_config = LlmConfig.from_env()
        return self._llm_config

    def _embedding(self) -> Any:
        if self._embedder is ...:
            from quanterm.llm.config import embeddings
            self._embedder = embeddings(self._config())
        return self._embedder

    def index(self) -> Any:
        if self._index is None:
            if self.store is None:
                raise RuntimeError('no store for the vector index')
            from quanterm.llm.vectors import VectorIndex
            config = self._config()
            self._index = VectorIndex(self.store, model=config.embed_model, dim=config.embed_dim)
        return self._index

    def sync(self) -> Dict[str, Any]:
        """Embed new or changed entries and remove entries that no longer exist. Idempotent."""
        index = self.index()
        current = set(index.ids(KIND))
        pending = [doc for doc in self.docs if doc.id not in current]
        written = 0
        if pending:
            vectors = self._embedding().embed_documents([f'{doc.title}. {doc.text}' for doc in pending])
            written = index.upsert([{'id': doc.id, 'kind': KIND, 'ref': doc.source, 'text': f'{doc.title}. {doc.text}', 'vec': vector,
                                     'meta': {'type': doc.type, 'entry': doc.entry, 'stages': list(doc.stages), 'title': doc.title}}
                                    for doc, vector in zip(pending, vectors)])
        removed = index.delete(sorted(current - set(self.by_id)))
        self.mode, self.reason, self._ready = 'vector', f'{len(self.docs)} documents indexed', True
        return {'written': written, 'removed': removed, 'documents': len(self.docs), 'fingerprint': fingerprint(self.docs), 'model': self._config().embed_model}

    def ensure(self) -> str:
        """Use the vector index when it can be synced; otherwise keyword ranking. Tried once per instance."""
        if not self._ready:
            self._ready = True
            if (os.environ.get('QUANTERM_AUTOQUANT_KNOWLEDGE') or 'auto').strip().lower() == 'keyword':
                self.mode, self.reason = 'keyword', 'QUANTERM_AUTOQUANT_KNOWLEDGE=keyword; keyword ranking'
                return self.mode
            try:
                self.sync()
            except Exception as exc:
                self.mode, self.reason = 'keyword', f'vector index unavailable ({type(exc).__name__}); keyword ranking'
                log.info('AutoQuant knowledge falls back to keyword ranking: %s', exc)
        return self.mode

    # Retrieval ---------------------------------------------------------------------------------
    def _for_stage(self, stage: Optional[str]) -> List[Document]:
        return [doc for doc in self.docs if stage is None or stage in doc.stages]

    def _keyword(self, query: str, stage: Optional[str], k: int) -> List[Tuple[Document, float]]:
        words = set(_tokens(query))
        scored = []
        for order, doc in enumerate(self._for_stage(stage)):
            terms = set(_tokens(f'{doc.title} {doc.text}'))
            overlap = len(words & terms) / (len(words) or 1)
            scored.append((doc, round(overlap, 4), order))
        scored.sort(key=lambda item: (-item[1], item[2]))
        return [(doc, score) for doc, score, _ in scored[:k]]

    def _vector(self, query: str, stage: Optional[str], k: int) -> List[Tuple[Document, float]]:
        # The corpus is a few dozen documents: rank them all, then keep this stage's top k.
        found = self.index().search(self._embedding().embed_query(query), k=len(self.docs), kind=KIND)
        out = [(self.by_id[item['id']], float(item['score'])) for item in found if item['id'] in self.by_id]
        return [(doc, score) for doc, score in out if stage is None or stage in doc.stages][:k]

    def retrieve(self, query: str, *, stage: Optional[str] = None, k: int = 3) -> List[Dict[str, Any]]:
        """Top-k documents for an agent: [{'text', 'source', 'score', 'id'}] (the shape the context broker takes)."""
        ranked: List[Tuple[Document, float]] = []
        if self.mode == 'vector':
            try:
                ranked = self._vector(query, stage, k)
            except Exception as exc:
                self.mode, self.reason = 'keyword', f'vector search failed ({type(exc).__name__}); keyword ranking'
        if not ranked:
            ranked = self._keyword(query, stage, k)
        return [{'text': f'{doc.title}. {doc.text}', 'source': doc.source, 'score': score, 'id': doc.id} for doc, score in ranked]

    def status(self) -> Dict[str, Any]:
        indexed = None
        if self.store is not None:
            try:
                indexed = len(set(self.index().ids(KIND)) & set(self.by_id))
            except Exception:
                indexed = None
        mode, reason = self.mode, self.reason
        if not self._ready and indexed is not None:  # nothing tried yet in this instance: report what the index holds
            current = indexed == len(self.docs)
            mode = 'vector' if current else 'keyword'
            reason = 'index is in sync with knowledge.json' if current else f'{indexed} of {len(self.docs)} documents indexed; sync to embed the rest'
        return {'documents': len(self.docs), 'rules': len(self.data.get('rules') or []), 'mappings': len(self.data.get('mappings') or []),
                'fingerprint': fingerprint(self.docs), 'indexed': indexed, 'mode': mode, 'reason': reason}

    def listing(self) -> Dict[str, Any]:
        """Entries as the API shows them (filled text, no vectors)."""
        filled = {doc.source: doc.text for doc in self.docs}
        return {'rules': [{**{k: rule[k] for k in ('id', 'stages', 'title', 'probe')}, 'text': filled[f"rule:{rule['id']}"]} for rule in self.data.get('rules') or []],
                'mappings': [{k: mapping.get(k) for k in ('id', 'keywords', 'families', 'presets', 'direction', 'objective', 'text', 'examples')}
                             for mapping in self.data.get('mappings') or []]}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """``python -m quanterm.autoquant.knowledge sync``: embed the knowledge into the assistant's vector index."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    from quanterm.tasks.worker import worker_store
    base = KnowledgeBase(worker_store())
    if args[:1] == ['sync']:
        print(json.dumps(base.sync(), indent=2))
    else:
        print(json.dumps(base.status(), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
