"""Embed stored news and social text into the vector index.

Every news fetch is already persisted in ``news_items`` (see quanterm/news/service.py), so
ingestion reads that table directly — covering both per-symbol and market-wide items — and
upserts one embedding per item. Items already embedded for the current model are skipped so
re-runs only pay for new text.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from quanterm.storage.research import _unpack

from .config import LlmConfig, embeddings
from .vectors import VectorIndex

BATCH = 64


def _text(item: Dict[str, Any]) -> str:
    title = (item.get('title') or '').strip()
    summary = (item.get('summary') or '').strip()
    return (f'{title}. {summary}' if summary and summary not in title else title)[:2000]


def _stored_items(store: Any, *, days: int, symbols: Optional[List[str]]) -> List[Dict[str, Any]]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with store.connect() as db:
        if symbols:
            marks = ','.join('?' * len(symbols))
            rows = db.execute(
                f'SELECT DISTINCT i.id, i.body FROM news_items i JOIN news_mentions m ON m.item_id = i.id '
                f'WHERE m.symbol IN ({marks}) AND (i.published_at IS NULL OR i.published_at >= ?)',
                (*[s.upper() for s in symbols], since)).fetchall()
        else:
            rows = db.execute('SELECT id, body FROM news_items WHERE published_at IS NULL OR published_at >= ?', (since,)).fetchall()
    return [_unpack(row[1]) for row in rows]


def _existing_ids(store: Any, model: str) -> set:
    with store.connect() as db:
        return {row[0] for row in db.execute('SELECT id FROM llm_embeddings WHERE model=?', (model,)).fetchall()}


def ingest(store: Any, *, config: Optional[LlmConfig] = None, symbols: Optional[List[str]] = None, days: int = 120,
           fetch: bool = True, embedder: Any = None, progress: Optional[Callable[[float, str], None]] = None) -> Dict[str, Any]:
    """Embed stored news/social items (optionally fetching fresh news for ``symbols`` first)."""
    config = config or LlmConfig.from_env()
    report = progress or (lambda *_: None)
    if fetch and symbols:
        from quanterm.news.service import NewsService
        service = NewsService(store)
        for symbol in symbols:
            report(0.1, f'fetching news: {symbol}')
            try:
                service.fetch(symbol)
            except Exception:
                continue

    index = VectorIndex(store, model=config.embed_model, dim=config.embed_dim)
    items = _stored_items(store, days=days, symbols=symbols)
    done = _existing_ids(store, config.embed_model)
    pending = []
    for item in items:
        vid = f"news:{item['id']}"
        if vid in done or not _text(item):
            continue
        pending.append((vid, item))

    embedder = embedder if embedder is not None else embeddings(config)
    written = 0
    for start in range(0, len(pending), BATCH):
        chunk = pending[start:start + BATCH]
        report(0.2 + 0.7 * start / max(1, len(pending)), f'embedding {start + len(chunk)}/{len(pending)}')
        vectors = embedder.embed_documents([_text(item) for _, item in chunk])
        written += index.upsert([
            {'id': vid, 'kind': item.get('kind') or 'news', 'ref': item.get('url'), 'text': _text(item),
             'vec': vector,
             'meta': {'source': item.get('source'), 'url': item.get('url'), 'published_at': item.get('published_at'),
                      'symbols': item.get('tickers') or item.get('symbols') or [], 'sentiment': item.get('sentiment'),
                      'title': item.get('title')}}
            for (vid, item), vector in zip(chunk, vectors)])
    report(1.0, 'done')
    return {'scanned': len(items), 'embedded': written, 'skipped': len(items) - len(pending),
            'total': index.count(), 'model': config.embed_model, 'dim': config.embed_dim}
