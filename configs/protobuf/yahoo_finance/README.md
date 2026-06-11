# Yahoo Finance Protobuf Notes

`pricing.proto` documents the currently observed Yahoo Finance websocket pricing
payload. The websocket frame is JSON, and the `message` field contains a base64
protobuf payload.

Example envelope:

```json
{"type":"pricing","message":"CgRNU0ZUFT3qx0MY0Ljvz9ZnKgNOTVMwCDgERV4hHz9lgBQeQNgBBA=="}
```

Current decoder path:

- `decoder.type: yahoo_pricing` in `configs/data_sources.yaml`
- runtime decoder: `quanterm.feeds.sockets.decode_yahoo_pricing_message`

The runtime decoder does not yet compile or import this `.proto`; it uses a small
wire-format parser so research can continue without generated code. This schema
is the contract to validate before introducing generated protobuf classes.

