"""The source registry the data hub and pages use, built on the data-source catalog and its settings.

``resolve(name, kind)`` returns the connector config for a source: the provider's endpoint settings, the source's own
settings and, for keyed providers, ``api_key`` from Settings → Data sources (or the environment). It refuses sources whose
provider is turned off or still needs a key. ``public()`` lists every source for the pages' pickers, without credentials.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from quanterm.datasources import catalog, settings


class ApiDataSources:
    def __init__(self, path: Optional[str] = None) -> None:
        # ``path`` (the old YAML file) is accepted for compatibility and ignored: the catalog lives in quanterm.datasources.
        self.catalog = catalog

    def resolve(self, name: str, kind: str) -> Dict[str, Any]:
        if not isinstance(name, str):
            raise ValueError('source must be a configured source name')
        source = catalog.SOURCES.get(name)
        if source is None or source.kind != kind:
            raise ValueError(f'unknown {kind} source')
        provider = catalog.PROVIDERS[source.provider]
        if not settings.provider_enabled(provider.key):
            raise ValueError(f'{provider.label} is turned off in Settings → Data sources')
        config: Dict[str, Any] = {**provider.config, **source.config, 'provider': provider.key, 'kind': kind, 'label': source.label}
        if provider.credential:
            key = settings.credential(provider.credential.env)
            if key:
                config['api_key'] = key
            elif provider.credential.required:
                raise ValueError(f'add a {provider.label} {provider.credential.label.lower()} in Settings → Data sources')
        return config

    def status(self, name: str) -> Dict[str, Any]:
        source = catalog.SOURCES[name]
        try:
            self.resolve(name, source.kind)
            return {'configured': True, 'reason': None}
        except ValueError as exc:
            return {'configured': False, 'reason': str(exc)}

    def public(self) -> list[Dict[str, Any]]:
        defaults = {kind: settings.default_source(kind) for kind in catalog.KINDS}
        return [{'id': source.id, 'label': source.label, 'provider': source.provider, 'provider_label': catalog.PROVIDERS[source.provider].label,
                 'kind': source.kind, 'intervals': list(source.intervals), 'adjusted': source.adjusted, 'default': defaults[source.kind] == source.id,
                 **self.status(source.id)} for source in catalog.SOURCES.values()]
