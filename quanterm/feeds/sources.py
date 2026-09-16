"""Server-owned source registry; public metadata never exposes credentials."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml


class ApiDataSources:
    def __init__(self, path: Optional[str] = None) -> None:
        location = Path(path or os.environ.get('QUANTERM_SOURCES_CONFIG', str(Path(__file__).resolve().parents[2] / 'configs/api_sources.yaml')))
        self.config = yaml.safe_load(location.read_text())
        if not isinstance(self.config, dict) or not isinstance(self.config.get('sources'), dict):
            raise ValueError('source config must contain sources and providers mappings')

    def resolve(self, name: str, kind: str) -> Dict[str, Any]:
        if not isinstance(name, str):
            raise ValueError('source must be a configured source name')
        source = self.config['sources'].get(name)
        if not isinstance(source, dict) or source.get('kind') != kind:
            raise ValueError(f'unknown {kind} source')
        config = {**self.config.get('providers', {}).get(source['provider'], {}), **source}
        if config.get('enabled') is False:
            raise ValueError('source is disabled in the server configuration')
        key_env = config.get('api_key_env')
        if key_env and not os.environ.get(key_env) and not config.get('api_key'):
            raise ValueError(f'configure {key_env} on the API server to enable this source')
        return config

    def public(self) -> list[Dict[str, Any]]:
        result = []
        for name, source in self.config['sources'].items():
            try:
                self.resolve(name, source['kind'])
                enabled, reason = True, None
            except ValueError as exc:
                enabled, reason = False, str(exc)
            result.append({'id': name, 'label': source.get('label', name), 'provider': source['provider'], 'kind': source['kind'], 'configured': enabled, 'reason': reason})
        return result
