"""Configuration strategies for feed construction and materialization."""
from __future__ import annotations

import json
from dataclasses import dataclass
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Mapping, MutableMapping, Optional, Protocol, Union

from .api import ApiDataFeed, ApiProviderRegistry, DEFAULT_PROVIDER_REGISTRY, OptionsApiDataFeed, QuoteApiDataFeed, HistoricalApiDataFeed
from .converters import ConvertedDataFeed, FeedMaterializer, build_converter
from .datafeed import DataFeed, FileDataFeed
from .datamanager import DataManager, DataRequest
from .sockets import WebSocketApiDataFeed


class ConfigParser(Protocol):
    """Strategy for parsing feed configuration text."""

    def can_parse(self, path: Path) -> bool:
        ...

    def parse(self, text: str) -> Dict[str, Any]:
        ...


class JsonConfigParser:
    def can_parse(self, path: Path) -> bool:
        return path.suffix.lower() == ".json"

    def parse(self, text: str) -> Dict[str, Any]:
        return dict(json.loads(text))


class PyYamlConfigParser:
    def can_parse(self, path: Path) -> bool:
        return path.suffix.lower() in (".yaml", ".yml")

    def parse(self, text: str) -> Dict[str, Any]:
        try:
            import yaml  # type: ignore
        except Exception as exc:
            raise RuntimeError("YAML config parsing requires PyYAML") from exc
        return dict(yaml.safe_load(text) or {})


class MinimalYamlConfigParser:
    """Small fallback parser for simple mapping-only YAML configs.

    This is intentionally narrow: it keeps tests and local experiments working
    before PyYAML is installed, while production use should prefer PyYAML.
    """

    def can_parse(self, path: Path) -> bool:
        return path.suffix.lower() in (".yaml", ".yml")

    def parse(self, text: str) -> Dict[str, Any]:
        root: Dict[str, Any] = {}
        stack: list[tuple[int, MutableMapping[str, Any]]] = [(-1, root)]

        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].rstrip()
            if not line.strip():
                continue

            indent = len(line) - len(line.lstrip(" "))
            key, separator, value = line.strip().partition(":")
            if not separator:
                raise ValueError(f"Unsupported YAML line: {raw_line}")

            while stack and indent <= stack[-1][0]:
                stack.pop()
            parent = stack[-1][1]

            if value.strip() == "":
                child: Dict[str, Any] = {}
                parent[key] = child
                stack.append((indent, child))
            else:
                parent[key] = self._parse_scalar(value.strip())

        return root

    def _parse_scalar(self, value: str) -> Any:
        if value in ("true", "True"):
            return True
        if value in ("false", "False"):
            return False
        if value in ("null", "None", "~"):
            return None
        if value.startswith(("'", '"')) and value.endswith(("'", '"')):
            return value[1:-1]
        try:
            if "." in value:
                return float(value)
            return int(value)
        except ValueError:
            return value


class ConfigLoader:
    """Loads config files using parser strategies selected by file suffix."""

    def __init__(self, parsers: Optional[list[ConfigParser]] = None) -> None:
        self.parsers = parsers or [
            JsonConfigParser(),
            PyYamlConfigParser(),
            MinimalYamlConfigParser(),
        ]

    def load(self, path: Union[str, Path]) -> Dict[str, Any]:
        config_path = Path(path)
        text = config_path.read_text(encoding="utf-8")
        errors: list[Exception] = []

        for parser in self.parsers:
            if not parser.can_parse(config_path):
                continue
            try:
                return parser.parse(text)
            except Exception as exc:
                errors.append(exc)

        if config_path.suffix.lower() not in (".json", ".yaml", ".yml"):
            try:
                return JsonConfigParser().parse(text)
            except json.JSONDecodeError:
                pass

        if errors:
            raise errors[-1]
        raise ValueError(f"No config parser registered for {config_path.suffix or '<no suffix>'}")


@dataclass(frozen=True)
class FeedBuildContext:
    urlopen: Optional[Any] = None
    websocket_connect: Optional[Any] = None
    api_provider_registry: Optional[ApiProviderRegistry] = None
    apply_converter: bool = True


class FeedBuilder(Protocol):
    source_type: str

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        ...


class FileFeedBuilder:
    source_type = "file"

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        return FileDataFeed(config["path"], formats=config.get("format"))


class ApiFeedBuilder:
    source_type = "api"

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        return ApiDataFeed.from_config(config, urlopen=context.urlopen)


class QuoteApiDataFeedBuilder:
    source_type = "api_quote"

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        return QuoteApiDataFeed.from_config(
            config,
            urlopen=context.urlopen,
            provider_registry=context.api_provider_registry,
        )


class HistoricalApiFeedBuilder:
    source_type = "api_history"

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        return HistoricalApiDataFeed.from_config(
            config,
            urlopen=context.urlopen,
            provider_registry=context.api_provider_registry,
        )


class OptionsApiDataFeedBuilder:
    source_type = "api_options"

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        return OptionsApiDataFeed.from_config(
            config,
            urlopen=context.urlopen,
            provider_registry=context.api_provider_registry,
        )


class WebSocketApiDataFeedBuilder:
    source_type = "api_websocket"

    def build(self, config: Mapping[str, Any], context: FeedBuildContext) -> DataFeed:
        return WebSocketApiDataFeed.from_config(config, connect=context.websocket_connect)


class FeedFactory:
    """Builds DataFeed instances using source-type strategies."""

    def __init__(self, builders: Optional[list[FeedBuilder]] = None) -> None:
        self._builders: Dict[str, FeedBuilder] = {}
        for builder in builders or [
            FileFeedBuilder(),
            ApiFeedBuilder(),
            QuoteApiDataFeedBuilder(),
            HistoricalApiFeedBuilder(),
            OptionsApiDataFeedBuilder(),
            WebSocketApiDataFeedBuilder(),
        ]:
            self.register(builder)

    def register(self, builder: FeedBuilder) -> None:
        self._builders[builder.source_type] = builder

    def build(self, config: Mapping[str, Any], context: Optional[FeedBuildContext] = None) -> DataFeed:
        build_context = context or FeedBuildContext()
        source_type = str(config.get("type", "file"))
        try:
            feed = self._builders[source_type].build(config, build_context)
        except KeyError as exc:
            raise ValueError(f"Unsupported source type: {source_type}") from exc

        converter = build_converter(config.get("converter")) if build_context.apply_converter else None
        if converter is not None:
            return ConvertedDataFeed(feed, converter)
        return feed


class SourceMaterializer:
    """Materializes a configured source through the same feed factory."""

    def __init__(self, feed_factory: Optional[FeedFactory] = None) -> None:
        self.feed_factory = feed_factory or FeedFactory()

    def materialize(
        self,
        config: Mapping[str, Any],
        output_path: Union[str, Path],
        urlopen: Optional[Any] = None,
        websocket_connect: Optional[Any] = None,
        api_provider_registry: Optional[ApiProviderRegistry] = None,
    ) -> DataFeed:
        feed = self.feed_factory.build(
            config,
            FeedBuildContext(
                urlopen=urlopen,
                websocket_connect=websocket_connect,
                api_provider_registry=api_provider_registry,
                apply_converter=False,
            ),
        )
        converter = build_converter(config.get("converter"))
        materialize = config.get("materialize", {})
        request_config = config.get("request", {})
        if request_config and hasattr(feed, "fetch_ohlcv"):
            feed = RuntimeRequestDataFeed(
                feed,
                DataRequest.create(
                    symbols=request_config["symbols"],
                    start=request_config.get("start"),
                    end=request_config.get("end"),
                    timeframe=str(request_config.get("timeframe", config.get("interval", "1d"))),
                    source=str(config.get("type", "configured")),
                ),
            )
        file_format = materialize.get("format") if isinstance(materialize, Mapping) else None
        limit = materialize.get("limit") if isinstance(materialize, Mapping) else None
        options = dict(materialize) if isinstance(materialize, Mapping) else {}
        options.pop("format", None)
        options.pop("limit", None)
        return FeedMaterializer(feed, converter=converter).write(
            output_path,
            output_format=file_format,
            limit=limit,
            **options,
        )


class RuntimeRequestDataFeed(DataFeed):
    """Adapter for materializing request-aware feeds from config."""

    def __init__(self, feed: DataFeed, request: DataRequest) -> None:
        self.feed = feed
        self.request = request

    def __iter__(self):
        fetch = getattr(self.feed, "fetch_ohlcv")
        return iter(fetch(self.request))


class DataFeedConfigurator:
    """Facade for constructing data managers and feeds from config."""

    def __init__(
        self,
        loader: Optional[ConfigLoader] = None,
        feed_factory: Optional[FeedFactory] = None,
        materializer: Optional[SourceMaterializer] = None,
        api_provider_registry: Optional[ApiProviderRegistry] = None,
    ) -> None:
        self.loader = loader or ConfigLoader()
        self.feed_factory = feed_factory or FeedFactory()
        self.materializer = materializer or SourceMaterializer(self.feed_factory)
        self.api_provider_registry = api_provider_registry or DEFAULT_PROVIDER_REGISTRY

    def load_config(self, path: Union[str, Path]) -> Dict[str, Any]:
        return self.loader.load(path)

    def resolve_source_config(
        self,
        source_config: Mapping[str, Any],
        provider_configs: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        provider_name = source_config.get("provider")
        if provider_name is None or not provider_configs:
            return dict(source_config)
        provider_config = provider_configs.get(str(provider_name), {})
        if not isinstance(provider_config, Mapping):
            raise ValueError(f"Provider config for '{provider_name}' must be a mapping")
        return _merge_config(provider_config, source_config)

    def build_feed(
        self,
        config: Mapping[str, Any],
        urlopen: Optional[Any] = None,
        websocket_connect: Optional[Any] = None,
        apply_converter: bool = True,
    ) -> DataFeed:
        return self.feed_factory.build(
            config,
            FeedBuildContext(
                urlopen=urlopen,
                websocket_connect=websocket_connect,
                api_provider_registry=self.api_provider_registry,
                apply_converter=apply_converter,
            ),
        )

    def build_data_manager(
        self,
        path: Union[str, Path],
        urlopen: Optional[Any] = None,
        websocket_connect: Optional[Any] = None,
    ) -> DataManager:
        config = self.load_config(path)
        provider_configs = config.get("providers", {})
        feeds = {
            name: self.build_feed(
                self.resolve_source_config(source_config, provider_configs),
                urlopen=urlopen,
                websocket_connect=websocket_connect,
            )
            for name, source_config in config.get("sources", {}).items()
        }
        return DataManager(feeds=feeds, default_source=config.get("default_source"))

    def materialize_source(
        self,
        config: Mapping[str, Any],
        output_path: Union[str, Path],
        urlopen: Optional[Any] = None,
        websocket_connect: Optional[Any] = None,
    ) -> DataFeed:
        return self.materializer.materialize(
            config,
            output_path,
            urlopen=urlopen,
            websocket_connect=websocket_connect,
            api_provider_registry=self.api_provider_registry,
        )


def _merge_config(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> Dict[str, Any]:
    merged = deepcopy(dict(base))
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _merge_config(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


__all__ = [
    "ApiFeedBuilder",
    "ConfigLoader",
    "ConfigParser",
    "DataFeedConfigurator",
    "FeedBuildContext",
    "FeedBuilder",
    "FeedFactory",
    "FileFeedBuilder",
    "JsonConfigParser",
    "MinimalYamlConfigParser",
    "OptionsApiDataFeedBuilder",
    "PyYamlConfigParser",
    "SourceMaterializer",
    "QuoteApiDataFeedBuilder",
    "HistoricalApiFeedBuilder",
    "WebSocketApiDataFeedBuilder",
]
