"""Websocket-backed DataFeed implementations and decoder strategies."""
from __future__ import annotations

import base64
import binascii
import json
import struct
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, Dict, Iterator, List, Mapping, Optional, Protocol, Sequence, Union

from .datafeed import DataFeed


DEFAULT_WEBSOCKET_HEADERS = {
    "Origin": "https://finance.yahoo.com",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) QuanTerm/0.1",
}


class WebSocketMessageDecoder(Protocol):
    """Strategy for decoding raw websocket messages into feed rows."""

    def decode(self, message: Any) -> Dict[str, Any]:
        ...


class WebSocketApiDataFeed(DataFeed):
    """Async provider-backed websocket feed."""

    def __init__(
        self,
        symbols: Union[str, Sequence[str]],
        url: str,
        provider: str = "yahoo_finance",
        headers: Optional[Mapping[str, str]] = None,
        connect: Optional[Callable[..., Any]] = None,
        max_messages: Optional[int] = None,
        decoder: Optional[WebSocketMessageDecoder] = None,
    ) -> None:
        _ensure_provider(provider, {"yahoo_finance"})
        self.provider = provider
        self.symbols = _split_symbols(symbols) if isinstance(symbols, str) else [str(symbol) for symbol in symbols]
        self.url = url
        self.headers = {**DEFAULT_WEBSOCKET_HEADERS, **dict(headers or {})}
        self.connect = connect
        self.max_messages = max_messages
        self.decoder = decoder or JsonWebSocketMessageDecoder()
        self._running = False

    @classmethod
    def from_config(
        cls,
        config: Mapping[str, Any],
        connect: Optional[Callable[..., Any]] = None,
    ) -> "WebSocketApiDataFeed":
        symbols = config.get("symbols") or config.get("symbol")
        if symbols is None:
            raise ValueError("WebSocketApiDataFeed config requires symbols or symbol")
        url = config.get("url")
        if url is None:
            raise ValueError("WebSocketApiDataFeed config requires url")
        provider = str(config.get("provider", "yahoo_finance"))
        return cls(
            symbols=symbols,
            url=str(url),
            provider=provider,
            headers=config.get("headers"),
            connect=connect,
            max_messages=config.get("max_messages"),
            decoder=WebSocketDecoderFactory().build(config.get("decoder"), provider),
        )

    def __iter__(self) -> Iterator[Dict[str, Any]]:
        raise RuntimeError("WebSocketApiDataFeed is asynchronous; use `async for`")

    async def __aiter__(self) -> AsyncIterator[Dict[str, Any]]:  # type: ignore[override]
        connector = self.connect or websocket_connect
        count = 0
        self._running = True
        async with connector(self.url, headers=self.headers) as websocket:
            await websocket.send(json.dumps({"subscribe": self.symbols}))
            while self._running:
                message = await websocket.recv()
                yield self.decoder.decode(message)
                count += 1
                if self.max_messages is not None and count >= self.max_messages:
                    break
        self._running = False

    def close(self) -> None:
        self._running = False


def websocket_connect(url: str, headers: Mapping[str, str]) -> Any:
    try:
        import websockets  # type: ignore
    except Exception as exc:
        raise RuntimeError("WebSocketApiDataFeed requires the 'websockets' package") from exc
    return websockets.connect(url, additional_headers=dict(headers))


class JsonWebSocketMessageDecoder:
    def decode(self, message: Any) -> Dict[str, Any]:
        if isinstance(message, bytes):
            return {"raw": message}
        try:
            decoded = json.loads(message)
        except (TypeError, json.JSONDecodeError):
            return {"raw": message}
        return decoded if isinstance(decoded, dict) else {"data": decoded}


class Base64ProtobufDebugDecoder:
    def __init__(self, envelope_decoder: Optional[WebSocketMessageDecoder] = None) -> None:
        self.envelope_decoder = envelope_decoder or JsonWebSocketMessageDecoder()

    def decode(self, message: Any) -> Dict[str, Any]:
        envelope = self.envelope_decoder.decode(message)
        payload = _base64_payload_from_envelope(envelope)
        if payload is None:
            return envelope
        raw = _decode_base64_payload(payload)
        if raw is None:
            return envelope
        return {
            **envelope,
            "protobuf": {
                "length": len(raw),
                "hex": raw.hex(),
                "fields": _parse_protobuf_fields(raw),
            },
        }


class YahooPricingDecoder:
    def __init__(self, envelope_decoder: Optional[WebSocketMessageDecoder] = None) -> None:
        self.envelope_decoder = envelope_decoder or JsonWebSocketMessageDecoder()

    def decode(self, message: Any) -> Dict[str, Any]:
        envelope = self.envelope_decoder.decode(message)
        payload = _base64_payload_from_envelope(envelope)
        if envelope.get("type") != "pricing" or payload is None:
            return envelope

        raw = _decode_base64_payload(payload)
        if raw is None:
            return envelope

        fields = _parse_protobuf_fields(raw)
        field_by_number = {field["field"]: field for field in fields}
        timestamp_ms = _zigzag_decode(_field_varint(field_by_number, 3))
        decoded: Dict[str, Any] = {
            "type": envelope.get("type"),
            "symbol": _field_string(field_by_number, 1),
            "price": _field_float32(field_by_number, 2),
            "timestamp_ms": timestamp_ms,
            "timestamp": _timestamp_ms_to_iso(timestamp_ms),
            "exchange": _field_string(field_by_number, 5),
            "quote_type": _field_varint(field_by_number, 6),
            "market_hours": _field_varint(field_by_number, 7),
            "change_percent": _field_float32(field_by_number, 8),
            "change": _field_float32(field_by_number, 12),
            "price_hint": _field_varint(field_by_number, 27),
            "protobuf": {
                "length": len(raw),
                "fields": fields,
            },
        }
        return {key: value for key, value in decoded.items() if value is not None}


class WebSocketDecoderFactory:
    """Builds websocket decoder strategies from source config."""

    def build(self, config: Optional[Any], provider: str) -> WebSocketMessageDecoder:
        if config is None:
            return JsonWebSocketMessageDecoder()

        decoder_type = str(config.get("type", "json") if isinstance(config, Mapping) else config)
        if decoder_type == "json":
            return JsonWebSocketMessageDecoder()
        if decoder_type in ("protobuf_debug", "base64_protobuf_debug"):
            return Base64ProtobufDebugDecoder()
        if decoder_type == "yahoo_pricing":
            _ensure_provider(provider, {"yahoo_finance"})
            return YahooPricingDecoder()
        raise ValueError(f"Unsupported websocket decoder type: {decoder_type}")


def _parse_protobuf_fields(payload: bytes) -> List[Dict[str, Any]]:
    fields: List[Dict[str, Any]] = []
    index = 0
    while index < len(payload):
        tag, index = _read_varint(payload, index)
        field_number = tag >> 3
        wire_type = tag & 0x07
        field: Dict[str, Any] = {"field": field_number, "wire_type": wire_type}

        if wire_type == 0:
            value, index = _read_varint(payload, index)
            field["value"] = value
        elif wire_type == 1:
            raw = payload[index : index + 8]
            index += 8
            field["raw_hex"] = raw.hex()
            field["fixed64"] = struct.unpack("<Q", raw)[0]
            field["double"] = struct.unpack("<d", raw)[0]
        elif wire_type == 2:
            length, index = _read_varint(payload, index)
            raw = payload[index : index + length]
            index += length
            field["length"] = length
            field["raw_hex"] = raw.hex()
            try:
                field["value"] = raw.decode("utf-8")
            except UnicodeDecodeError:
                field["value_base64"] = base64.b64encode(raw).decode("ascii")
        elif wire_type == 5:
            raw = payload[index : index + 4]
            index += 4
            field["raw_hex"] = raw.hex()
            field["fixed32"] = struct.unpack("<I", raw)[0]
            field["float"] = struct.unpack("<f", raw)[0]
        else:
            field["error"] = f"unsupported wire type {wire_type}"
            fields.append(field)
            break

        fields.append(field)
    return fields


def _read_varint(payload: bytes, index: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while index < len(payload):
        byte = payload[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, index
        shift += 7
    raise ValueError("truncated protobuf varint")


def _base64_payload_from_envelope(envelope: Mapping[str, Any]) -> Optional[str]:
    payload = envelope.get("message")
    return payload if isinstance(payload, str) else None


def _decode_base64_payload(payload: str) -> Optional[bytes]:
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None


def _field_string(fields: Mapping[int, Mapping[str, Any]], number: int) -> Optional[str]:
    value = fields.get(number, {}).get("value")
    return value if isinstance(value, str) else None


def _field_float32(fields: Mapping[int, Mapping[str, Any]], number: int) -> Optional[float]:
    value = fields.get(number, {}).get("float")
    return float(value) if value is not None else None


def _field_varint(fields: Mapping[int, Mapping[str, Any]], number: int) -> Optional[int]:
    value = fields.get(number, {}).get("value")
    return int(value) if isinstance(value, int) else None


def _zigzag_decode(value: Optional[int]) -> Optional[int]:
    if value is None:
        return None
    return (value >> 1) ^ -(value & 1)


def _timestamp_ms_to_iso(value: Optional[int]) -> Optional[str]:
    if value is None:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).replace(microsecond=0).isoformat()


def _split_symbols(symbols: str) -> List[str]:
    return [symbol.strip() for symbol in symbols.split(",") if symbol.strip()]


def _ensure_provider(provider: str, supported: set[str]) -> None:
    if provider not in supported:
        choices = ", ".join(sorted(supported))
        raise ValueError(f"Unsupported provider '{provider}'. Supported providers: {choices}")


__all__ = [
    "Base64ProtobufDebugDecoder",
    "JsonWebSocketMessageDecoder",
    "WebSocketApiDataFeed",
    "WebSocketDecoderFactory",
    "WebSocketMessageDecoder",
    "YahooPricingDecoder",
    "websocket_connect",
]
