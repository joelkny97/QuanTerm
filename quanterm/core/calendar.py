"""Regular trading sessions per venue. Exchange holidays and half days are not modeled."""
from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo


def _minutes(value: str) -> int:
    hour, minute = value.split(':')
    return int(hour) * 60 + int(minute)


def session_state(venue: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return {'state': open|closed|break, 'local_time': HH:MM} for a venue definition.

    Venue kinds: `regular` (open/close with optional breaks, Mon–Fri),
    `fx` (Sun 17:00 – Fri 17:00 New York), `globex` (fx hours with a 17:00–18:00 daily halt),
    `always` (24/7, e.g. crypto).
    """
    now = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(venue['timezone']))
    local = now.strftime('%H:%M')
    minutes, weekday = now.hour * 60 + now.minute, now.weekday()  # Monday == 0
    kind = venue.get('kind', 'regular')
    if kind == 'always':
        return {'state': 'open', 'local_time': local}
    if kind in ('fx', 'globex'):
        # Week opens Sunday 17:00 (fx) / 18:00 (globex) and closes Friday 17:00, New York time.
        reopen = 17 * 60 if kind == 'fx' else 18 * 60
        if weekday == 5 or (weekday == 4 and minutes >= 17 * 60) or (weekday == 6 and minutes < reopen):
            return {'state': 'closed', 'local_time': local}
        if kind == 'globex' and 17 * 60 <= minutes < 18 * 60:
            return {'state': 'break', 'local_time': local}
        return {'state': 'open', 'local_time': local}
    if weekday >= 5:
        return {'state': 'closed', 'local_time': local}
    if not _minutes(venue['open']) <= minutes < _minutes(venue['close']):
        return {'state': 'closed', 'local_time': local}
    for start, end in venue.get('breaks', []):
        if _minutes(start) <= minutes < _minutes(end):
            return {'state': 'break', 'local_time': local}
    return {'state': 'open', 'local_time': local}


def session_close(venue: Dict[str, Any]) -> time:
    """Local regular close used to decide when a daily bar is complete."""
    kind = venue.get('kind', 'regular')
    if kind == 'always':
        return time(23, 59)
    if kind != 'regular':
        return time(17, 0)
    hour, minute = venue['close'].split(':')
    return time(int(hour), int(minute))
