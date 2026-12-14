"""Tracing the assistant with a self-hosted Langfuse (docs/assistant-architecture.md, "Tracing with Langfuse").

- ``settings``: on/off, the Langfuse host and keys (secret key encrypted), the gate URL; configured in the admin console.
- ``gate``: single-use tickets and gate sessions, so the Langfuse UI is reachable only through the admin console.
- ``langfuse``: the client and LangChain callback handler for a run, with redaction of emails, keys and tokens.
"""
