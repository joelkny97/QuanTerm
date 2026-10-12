"""Best-effort job/signal event fan-out over Redis pub/sub.

The stream service forwards these events to browsers. Publishing never fails the
caller: REST polling stays the source of truth.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

CHANNEL = 'quanterm:events'
log = logging.getLogger(__name__)


class EventPublisher:
    def __init__(self, url: Optional[str] = None) -> None:
        self._client = None
        if url and url.startswith(('redis://', 'rediss://')):
            import redis
            self._client = redis.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    def publish(self, event: Dict[str, Any]) -> None:
        if self._client is None:
            return
        try:
            self._client.publish(CHANNEL, json.dumps(event, separators=(',', ':')))
        except Exception:  # pragma: no cover - depends on Redis availability
            log.warning('Unable to publish %s event', event.get('type'), exc_info=True)

    def job(self, job: Optional[Dict[str, Any]]) -> None:
        if job:
            self.publish({'type': 'job', **job})
