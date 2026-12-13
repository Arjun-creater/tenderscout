"""Tracing: OpenTelemetry spans for analyses, graph nodes, LLM and MCP calls.

audit_log already records every call as a row. A trace adds the shape of a
run: which node made which LLM and tool calls, nested, on a timeline, so
"why was this analysis slow / what did the model see" is one click.

Why OpenTelemetry and not a vendor SDK: the code only emits standard spans
over OTLP. Phoenix (local, `make tracing-up`), Langfuse, Jaeger or any other
OTLP backend is a change to TRACING_ENDPOINT in .env, not to the code.

Attributes follow two conventions at once, both cheap: OpenInference
(`openinference.span.kind`, `llm.*`, `input.value`), which Phoenix renders
as LLM / tool / agent spans, and OpenTelemetry's GenAI conventions
(`gen_ai.*`), which Langfuse and others read.

Off unless TRACING_ENDPOINT is set: then the global tracer is OpenTelemetry's
no-op, and every `with tracer.start_as_current_span(...)` costs next to
nothing. Tests install an in-memory exporter instead (tests/test_tracing.py).
"""

import json
import logging
from collections.abc import Mapping, MutableMapping
from typing import Any

from opentelemetry import propagate, trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span

from core.config import Settings, get_settings

log = logging.getLogger(__name__)

# A ProxyTracer: safe to create at import, before (or without) setup.
tracer = trace.get_tracer("tenderscout")

# OpenInference span kinds.
AGENT, CHAIN, LLM, TOOL = "AGENT", "CHAIN", "LLM", "TOOL"
KIND = "openinference.span.kind"
MAX_CONTENT_CHARS = 8000  # a span attribute is not a document store

_configured = False


def setup_tracing(service: str, settings: Settings | None = None) -> bool:
    """Send spans to TRACING_ENDPOINT, if set. Call once per process.

    In a forking server (Celery prefork) call it in the child, after the
    fork: the exporter's background thread does not survive a fork.
    """
    global _configured
    s = settings or get_settings()
    if not s.tracing_endpoint or _configured:
        return _configured
    # Imported here: only processes that actually export pay for it.
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    exporter = OTLPSpanExporter(endpoint=s.tracing_endpoint, headers=_headers(s.tracing_headers))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _configured = True
    # The endpoint is not secret; the headers are, and are never logged.
    log.info("tracing to %s as %s", s.tracing_endpoint, service)
    return True


def _headers(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    pairs = (p.split("=", 1) for p in raw.get_secret_value().split(",") if "=" in p)
    return {k.strip(): v.strip() for k, v in pairs}


def capture_content() -> bool:
    return get_settings().tracing_capture_content


def set_content(span: Span, key: str, value: object) -> None:
    """Put a prompt / output on the span, only when content capture is on."""
    if not capture_content() or not span.is_recording():
        return
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    span.set_attribute(key, text[:MAX_CONTENT_CHARS])


# --- propagation across MCP calls -------------------------------------------------
# The MCP servers are separate processes. The client puts the W3C
# `traceparent` header into the request's `_meta` (MCP's slot for request
# metadata) and the server continues the same trace from it, so a tool's span
# nests under the node that called it, across containers.


def inject(meta: MutableMapping[str, Any]) -> None:
    propagate.inject(meta)


def extract(meta: Mapping[str, Any]) -> Context:
    return propagate.extract({k: str(v) for k, v in meta.items() if isinstance(v, str)})
