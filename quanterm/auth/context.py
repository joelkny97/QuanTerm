"""Who the current work belongs to.

The API sets the signed-in user for each request; stores read ``owner()`` to filter and stamp user-owned rows.
Background work (job runners, thread pools, Celery tasks) carries the user explicitly with ``carry`` or ``acting_as``,
because context variables do not follow work into other threads by themselves.

Without a signed-in user (CLI tools, tests with authentication off), work belongs to the built-in ``local`` user.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable, Dict, Iterator, Optional

LOCAL_USER = 'local'
_current: ContextVar[Optional[Dict[str, Any]]] = ContextVar('quanterm_user', default=None)


def current_user() -> Optional[Dict[str, Any]]:
    return _current.get()


def owner() -> str:
    """The id that user-owned rows are stamped and filtered with."""
    user = _current.get()
    return user['id'] if user else LOCAL_USER


def set_user(user: Optional[Dict[str, Any]]) -> Any:
    return _current.set(user)


def reset_user(token: Any) -> None:
    _current.reset(token)


@contextmanager
def acting_as(user: Optional[Dict[str, Any]]) -> Iterator[None]:
    token = _current.set(user)
    try:
        yield
    finally:
        _current.reset(token)


def as_owner(owner_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """A minimal user record for background work that only knows the owner id."""
    return {'id': owner_id} if owner_id and owner_id != LOCAL_USER else None


def carry(function: Callable[..., Any]) -> Callable[..., Any]:
    """Binds the current user to ``function`` so it runs as that user in another thread."""
    user = _current.get()

    @wraps(function)
    def run(*args: Any, **kwargs: Any) -> Any:
        with acting_as(user):
            return function(*args, **kwargs)
    return run
