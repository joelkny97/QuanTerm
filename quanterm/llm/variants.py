"""A/B mode for the assistant: which implementation answers, and how they compare.

- ``orchestrated`` (variant A): specialists, the evidence ledger, drafts and the answering agent (``agent/``).
- ``single`` (variant B): the original single guarded graph (``single.py``).
- ``ab``: each conversation (or one-shot question) is assigned A or B once, from a stable hash of its id, so follow-ups
  stay on the same variant; ``b_share`` is the percentage sent to B.

The mode is set in the admin console (Assistant view) or with ``QUANTERM_LLM_MODE`` / ``QUANTERM_LLM_AB_SHARE``; saved
settings win. Users are not told which variant answered; administrators see it with each answer, traces are tagged
``variant:<name>``, and ``results`` compares the variants from saved conversation turns and feedback.
"""
from __future__ import annotations

import hashlib
import json
import os
from statistics import median
from typing import Any, Dict, List, Optional

from quanterm.storage.research import _now

MODES = ('orchestrated', 'single', 'ab')
VARIANTS = ('orchestrated', 'single')
LABELS = {'orchestrated': 'A · orchestrated specialists', 'single': 'B · single graph'}


def assign(mode: str, b_share: int, key: str) -> str:
    """The variant for a conversation or question id: fixed for the id, so a conversation never switches."""
    if mode in VARIANTS:
        return mode
    bucket = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % 100
    return 'single' if bucket < b_share else 'orchestrated'


class AssistantSettings:
    def __init__(self, store: Any) -> None:
        self.store = store
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS assistant_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT)')

    def current(self) -> Dict[str, Any]:
        with self.store.connect() as db:
            saved = {row[0]: row[1] for row in db.execute('SELECT key, value FROM assistant_settings').fetchall()}
        mode = saved.get('mode') or os.environ.get('QUANTERM_LLM_MODE', '').strip().lower() or 'orchestrated'
        try:
            share = int(saved.get('b_share') or os.environ.get('QUANTERM_LLM_AB_SHARE') or 50)
        except ValueError:
            share = 50
        return {'mode': mode if mode in MODES else 'orchestrated', 'b_share': min(max(share, 0), 100), 'origin': 'console' if 'mode' in saved else 'environment'}

    def update(self, *, mode: str, b_share: Any = None, by: Optional[str] = None) -> Dict[str, Any]:
        if mode not in MODES:
            raise ValueError(f'mode must be one of {", ".join(MODES)}')
        rows = {'mode': mode}
        if b_share is not None:
            try:
                share = int(b_share)
            except (TypeError, ValueError) as exc:
                raise ValueError('the B share is a whole percentage from 0 to 100') from exc
            if not 0 <= share <= 100:
                raise ValueError('the B share is a whole percentage from 0 to 100')
            rows['b_share'] = str(share)
        with self.store.connect() as db:
            for key, value in rows.items():
                db.execute('INSERT INTO assistant_settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) '
                           'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by',
                           (key, value, _now(), by))
        return self.current()

    def choose(self, key: str) -> str:
        current = self.current()
        return assign(current['mode'], current['b_share'], key)


def results(store: Any) -> List[Dict[str, Any]]:
    """Per variant, over every saved conversation turn: answers, how they verified, user ratings and time per answer."""
    from quanterm.auth.ownership import _exists
    stats: Dict[str, Dict[str, Any]] = {name: {'variant': name, 'label': LABELS[name], 'turns': 0, 'answered': 0, 'clean': 0, 'redacted': 0,
                                                'template': 0, 'refused': 0, 'failed': 0, 'ratings': 0, 'helpful': 0, 'ms': []} for name in VARIANTS}
    ratings: Dict[str, Any] = {}
    rows: List[Any] = []
    with store.connect() as db:
        if _exists(db, store, 'llm_feedback'):
            ratings = {row[0]: row[1] for row in db.execute('SELECT turn_id, value FROM llm_feedback').fetchall()}
        if _exists(db, store, 'llm_turns'):
            rows = db.execute('SELECT id, status, body FROM llm_turns').fetchall()
    for key, status, body in rows:
        try:
            turn = json.loads(body)
        except ValueError:
            continue
        found = stats.get(turn.get('variant') or 'orchestrated')
        if found is None:
            continue
        found['turns'] += 1
        output = (turn.get('guard') or {}).get('output')
        if status == 'failed':
            found['failed'] += 1
        elif turn.get('intent') in ('refuse', 'clarify'):
            found['refused'] += 1
        elif output in ('from_data', 'computed'):
            found['template'] += 1
        elif output in ('clean', 'redacted'):
            found['answered'] += 1
            found[output] += 1
            found['ms'].append(sum(step.get('ms') or 0 for step in turn.get('trace') or []))
        if key in ratings:
            found['ratings'] += 1
            found['helpful'] += int(ratings[key] == 1)
    out = []
    for item in stats.values():
        timings = item.pop('ms')
        item['verified_rate'] = round(item['clean'] / item['answered'], 3) if item['answered'] else None
        item['helpful_rate'] = round(item['helpful'] / item['ratings'], 3) if item['ratings'] else None
        item['median_seconds'] = round(median(timings) / 1000, 1) if timings else None
        out.append(item)
    return out
