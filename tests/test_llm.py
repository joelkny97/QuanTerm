"""Assistant: vector index, ingest, retrieval and API routes (offline — no live LLM)."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import numpy as np
import pytest
from flask import Flask

from quanterm.llm.config import LlmConfig
from quanterm.llm.ingest import ingest
from quanterm.llm.service import LlmService
from quanterm.llm.vectors import VectorIndex
from quanterm.news.service import NewsService
from quanterm.storage import ResearchStore
from quanterm.storage.research import _pack
from services.api.llm import llm_routes


class FakeEmbedder:
    """Deterministic, offline embeddings: a short vector seeded from the text hash."""

    def __init__(self, dim: int = 4) -> None:
        self.dim = dim

    def _vec(self, text: str):
        digest = hashlib.sha1(text.encode()).digest()
        vector = np.frombuffer(digest[: self.dim], dtype=np.uint8).astype('float32')
        return (vector / (np.linalg.norm(vector) or 1.0)).tolist()

    def embed_documents(self, texts):
        return [self._vec(text) for text in texts]

    def embed_query(self, text):
        return self._vec(text)


@pytest.fixture
def store(tmp_path) -> ResearchStore:
    return ResearchStore(str(tmp_path / 'llm.sqlite3'))


def test_vector_index_roundtrip_and_model_isolation(store: ResearchStore) -> None:
    index = VectorIndex(store, model='fake', dim=4)
    index.upsert([
        {'id': 'news:a', 'kind': 'news', 'ref': 'http://a', 'text': 'Apple earnings beat', 'vec': [1, 0, 0, 0], 'meta': {'source': 'CNBC'}},
        {'id': 'news:b', 'kind': 'social', 'ref': 'http://b', 'text': 'Oil falls', 'vec': [0, 1, 0, 0], 'meta': {'source': 'Reddit'}},
    ])
    assert index.count() == 2
    top = index.search([0.9, 0.1, 0, 0], k=1)
    assert top and top[0]['id'] == 'news:a' and top[0]['meta']['source'] == 'CNBC'
    assert index.search([0, 1, 0, 0], k=1, kind='news')[0]['id'] == 'news:a', 'kind filter excludes the social item'

    # Another model's rows are ignored by this model's count and search, so models never mix.
    VectorIndex(store, model='other', dim=4).upsert([{'id': 'news:c', 'kind': 'news', 'ref': None, 'text': 'x', 'vec': [0, 0, 1, 0], 'meta': {}}])
    assert index.count() == 2 and VectorIndex(store, model='other', dim=4).count() == 1
    assert all(hit['id'] != 'news:c' for hit in index.search([0, 0, 1, 0], k=5)), 'other-model rows are not retrieved'


def test_vector_index_rejects_wrong_dimension(store: ResearchStore) -> None:
    index = VectorIndex(store, model='fake', dim=4)
    with pytest.raises(ValueError):
        index.upsert([{'id': 'x', 'kind': 'news', 'ref': None, 'text': 't', 'vec': [1, 2, 3], 'meta': {}}])


def _seed_news(store: ResearchStore) -> None:
    NewsService(store)  # creates the news tables
    now = datetime.now(timezone.utc).isoformat()
    items = [
        {'id': '1', 'kind': 'news', 'title': 'Apple raises guidance', 'summary': 'strong iPhone demand', 'url': 'http://1', 'source': 'CNBC', 'published_at': now, 'tickers': ['AAPL']},
        {'id': '2', 'kind': 'social', 'title': 'NVDA squeeze incoming', 'summary': '', 'url': 'http://2', 'source': 'Reddit', 'published_at': now, 'tickers': ['NVDA']},
    ]
    with store.connect() as db:
        for item in items:
            db.execute('INSERT INTO news_items VALUES (?,?,?,?,?,?)', (item['id'], 'x', item['kind'], item['published_at'], now, _pack(item)))
            db.execute('INSERT INTO news_mentions VALUES (?,?,?)', (item['id'], item['tickers'][0], item['published_at']))


def test_ingest_embeds_stored_news_and_is_idempotent(store: ResearchStore) -> None:
    _seed_news(store)
    config = LlmConfig(embed_model='fake', embed_dim=4)
    first = ingest(store, config=config, fetch=False, embedder=FakeEmbedder())
    assert first['embedded'] == 2 and first['total'] == 2
    again = ingest(store, config=config, fetch=False, embedder=FakeEmbedder())
    assert again['embedded'] == 0 and again['skipped'] == 2, 'already-embedded items are skipped on re-run'

    hits = ingest(store, config=config, fetch=False, embedder=FakeEmbedder(), symbols=['AAPL'])
    assert hits['scanned'] == 1, 'symbol filter restricts to mentioned items'


def test_service_search_uses_index(store: ResearchStore) -> None:
    config = LlmConfig(embed_model='fake', embed_dim=4)
    service = LlmService(store, config=config, embedder=FakeEmbedder())
    service.index.upsert([{'id': 'news:a', 'kind': 'news', 'ref': 'http://a', 'text': 'Apple earnings beat', 'vec': FakeEmbedder().embed_query('Apple earnings beat'), 'meta': {'source': 'CNBC', 'title': 'Apple earnings beat'}}])
    results = service.search('Apple earnings beat', k=1)
    assert results and results[0]['id'] == 'news:a'
    with pytest.raises(ValueError):
        service.search('   ')


def test_status_reports_unreachable_ollama_endpoint(store: ResearchStore) -> None:
    config = LlmConfig(provider='ollama', embed_provider='ollama', base_url='http://127.0.0.1:1', embed_model='fake', embed_dim=4)
    status = LlmService(store, config=config).status()
    assert status['provider'] == 'ollama' and status['reachable'] is False and status['chat_ready'] is False and status['vectors'] == 0


def test_config_defaults_to_claude_with_local_embeddings(monkeypatch) -> None:
    for var in ('QUANTERM_LLM_PROVIDER', 'QUANTERM_EMBED_PROVIDER', 'QUANTERM_LLM_MODEL', 'QUANTERM_EMBED_MODEL', 'QUANTERM_EMBED_DIM'):
        monkeypatch.delenv(var, raising=False)
    config = LlmConfig.from_env()
    assert config.provider == 'anthropic' and config.chat_model == 'claude-opus-5-5'
    assert config.embed_provider == 'fastembed' and config.embed_model == 'BAAI/bge-small-en-v1.5' and config.embed_dim == 384


def test_config_ollama_provider_defaults(monkeypatch) -> None:
    monkeypatch.setenv('QUANTERM_LLM_PROVIDER', 'ollama')
    for var in ('QUANTERM_EMBED_PROVIDER', 'QUANTERM_LLM_MODEL', 'QUANTERM_EMBED_MODEL', 'QUANTERM_EMBED_DIM'):
        monkeypatch.delenv(var, raising=False)
    config = LlmConfig.from_env()
    assert config.provider == 'ollama' and config.chat_model == 'qwen2.5:3b-instruct'
    assert config.embed_provider == 'ollama' and config.embed_model == 'nomic-embed-text' and config.embed_dim == 768


# --- API routes with a stub service and job queue (no network) ---

class FakeService:
    def status(self):
        return {'reachable': True, 'chat_ready': True, 'vectors': 3, 'chat_model': 'm'}

    def search(self, query, *, k=6, kind=None):
        return [{'id': 'news:a', 'text': query, 'score': 0.9, 'meta': {}}]

    def chat(self, prompt, *, symbol=None, k=6):
        return {'answer': f'about {symbol or "market"}', 'sources': [], 'tool_calls': [{'tool': 'get_fundamentals', 'input': {'symbol': symbol}}], 'model': 'm'}


class FakeJobs:
    def submit(self, rows, config):
        self.config = config
        return {'id': 'a' * 32, 'status': 'queued'}

    def get(self, key, *, include_result=False):
        return {'id': key, 'status': 'succeeded', 'result': {'embedded': 5, 'total': 5}}


@pytest.fixture
def client(store: ResearchStore):
    app = Flask(__name__)
    app.register_blueprint(llm_routes(store, FakeService(), FakeJobs()))
    return app.test_client()


def test_status_and_search_routes(client) -> None:
    assert client.get('/v1/llm/status').get_json()['vectors'] == 3
    body = client.get('/v1/llm/search?q=apple&k=2').get_json()
    assert body['results'][0]['id'] == 'news:a'
    assert client.get('/v1/llm/search?q=').status_code == 400


def test_chat_route_validates_and_returns_answer(client) -> None:
    assert client.post('/v1/llm/chat', json={}).status_code == 400
    ok = client.post('/v1/llm/chat', json={'prompt': 'how is it going', 'symbol': 'AAPL'})
    payload = ok.get_json()
    assert payload['answer'] == 'about AAPL' and payload['tool_calls'][0]['tool'] == 'get_fundamentals'


def test_ingest_route_enqueues_job(client) -> None:
    response = client.post('/v1/llm/ingest', json={'symbols': ['AAPL']})
    assert response.status_code == 202 and len(response.get_json()['id']) == 32
    assert client.get('/v1/llm/jobs/' + 'a' * 32).get_json()['result']['embedded'] == 5
