"""Discover SDK strategies in the local strategy folder and installed entry points."""
from __future__ import annotations

import hashlib
import importlib.util
import inspect
import os
import re
import sys
import traceback
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Optional, Type

from . import Strategy

_KEY = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}:[A-Za-z_][A-Za-z0-9_]{0,63}')
_lock = RLock()
_cache: Dict[str, Any] = {'signature': None, 'strategies': {}, 'errors': {}}


def strategy_path() -> Path:
    return Path(os.environ.get('QUANTERM_STRATEGY_PATH') or Path.cwd() / 'user_strategies').resolve()


def _signature(folder: Path) -> tuple:
    if not folder.is_dir():
        return (str(folder),)
    return (str(folder), *sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in folder.glob('*.py')))


def _load_file(path: Path, strategies: Dict[str, Dict[str, Any]], errors: Dict[str, str]) -> None:
    digest = hashlib.sha1(str(path).encode()).hexdigest()[:10]
    module_name = f'quanterm_user_strategies.{path.stem}_{digest}'
    try:
        spec = importlib.util.spec_from_file_location(module_name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
    except Exception:
        errors[path.name] = traceback.format_exc(limit=3)[-1500:]
        return
    for _, cls in inspect.getmembers(module, inspect.isclass):
        if issubclass(cls, Strategy) and cls is not Strategy and cls.__module__ == module_name and not inspect.isabstract(cls):
            key = f'{path.stem}:{cls.__name__}'
            strategies[key] = {'key': key, 'cls': cls, 'file': path.name}


def _load_entry_points(strategies: Dict[str, Dict[str, Any]], errors: Dict[str, str]) -> None:
    try:
        from importlib.metadata import entry_points
        group = entry_points().select(group='quanterm.strategies') if hasattr(entry_points(), 'select') else entry_points().get('quanterm.strategies', [])
    except Exception:
        return
    for point in group:
        try:
            cls = point.load()
            if inspect.isclass(cls) and issubclass(cls, Strategy):
                key = f'{point.name}:{cls.__name__}'
                strategies[key] = {'key': key, 'cls': cls, 'file': f'entry point {point.value}'}
        except Exception:
            errors[f'entry point {point.name}'] = traceback.format_exc(limit=3)[-1500:]


def discover(reload: bool = False) -> Dict[str, Any]:
    """Return {'strategies': {key: info}, 'errors': {file: traceback}}; rescans when files change."""
    folder = strategy_path()
    with _lock:
        signature = _signature(folder)
        if reload or signature != _cache['signature']:
            strategies: Dict[str, Dict[str, Any]] = {}
            errors: Dict[str, str] = {}
            if folder.is_dir():
                for path in sorted(folder.glob('*.py')):
                    if not path.name.startswith('_'):
                        _load_file(path, strategies, errors)
            _load_entry_points(strategies, errors)
            _cache.update(signature=signature, strategies=strategies, errors=errors)
        return {'strategies': dict(_cache['strategies']), 'errors': dict(_cache['errors']), 'path': str(folder)}


def get(key: str) -> Type[Strategy]:
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError('strategy key must look like module:ClassName')
    found = discover()['strategies'].get(key) or discover(reload=True)['strategies'].get(key)
    if found is None:
        raise ValueError(f'custom strategy {key} not found in {strategy_path()}')
    return found['cls']


def describe(info: Dict[str, Any]) -> Dict[str, Any]:
    cls = info['cls']
    return {'key': info['key'], 'file': info['file'], 'name': cls.name or cls.__name__, 'version': cls.version,
            'description': (cls.description or (cls.__doc__ or '').strip().split('\n')[0])[:300], 'universe': list(cls.universe), 'allow_short': bool(getattr(cls, 'allow_short', False)), 'kind': getattr(cls, 'kind', 'single'), 'params': cls.param_schema()}


def instantiate(key: str, params: Optional[Dict[str, Any]] = None) -> Strategy:
    cls = get(key)
    return cls(cls.build_params(params))
