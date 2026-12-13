"""Tracing: the span tree of a real (FakeLLM) analysis, and the node wrapper.

Spans go to an in-memory exporter: nothing leaves the process.
"""

import uuid
from collections.abc import Iterator

import pytest
from langgraph.errors import GraphInterrupt
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import core.tracing
from agents.traced import traced_node
from core.config import Settings
from core.tracing import setup_tracing
from mcp_servers.common.deps import ServerDeps
from tests.bid_fakes import demo_llm
from tests.test_bid_decision import Harness

EXPORTER = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(EXPORTER))
# Global and set-once per process: every test in the session now records spans
# in memory (cheap), and these tests read them.
trace.set_tracer_provider(_provider)


@pytest.fixture
def harness(
    demo: dict[str, uuid.UUID], mcp_deps: ServerDeps, sessions: async_sessionmaker[AsyncSession]
) -> Harness:
    return Harness(demo, mcp_deps, sessions, demo_llm())


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    EXPORTER.clear()
    yield EXPORTER
    EXPORTER.clear()


def _by_name(spans: tuple[ReadableSpan, ...], name: str) -> list[ReadableSpan]:
    return [s for s in spans if s.name == name]


def _one(spans: tuple[ReadableSpan, ...], name: str) -> ReadableSpan:
    found = _by_name(spans, name)
    assert len(found) == 1, (name, [s.name for s in spans])
    return found[0]


def _parent(span: ReadableSpan, spans: tuple[ReadableSpan, ...]) -> ReadableSpan | None:
    assert span.parent is not None, span.name
    return next((s for s in spans if s.context.span_id == span.parent.span_id), None)


@pytest.mark.db
async def test_an_analysis_is_one_trace_of_nodes_llm_and_tool_calls(
    harness: Harness, spans: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The default, whatever the developer's .env says.
    monkeypatch.setattr(core.tracing, "capture_content", lambda: False)
    await harness.start()  # runs to the decision point
    got = spans.get_finished_spans()

    root = _one(got, "bid analysis")
    assert root.parent is None
    assert root.attributes is not None
    assert root.attributes["session.id"] == str(harness.analysis_id)
    assert root.attributes["analysis.step"] == "start"
    assert root.attributes["analysis.status"] == "awaiting_decision"
    assert {s.context.trace_id for s in got} == {root.context.trace_id}, "one trace"

    # Every node is a direct child of the run, the parallel checkers included.
    nodes = ["load_tender", "extract_requirements", "financial_checker", "experience_checker",
             "certificate_checker", "risk_analyzer", "aggregator"]  # fmt: skip
    for node in nodes:
        assert _parent(_one(got, f"node {node}"), got) is root, node

    # Pausing for a person is not an error.
    decision = _one(got, "node human_decision")
    assert decision.attributes and decision.attributes["langgraph.interrupted"] is True
    assert decision.status.status_code is not StatusCode.ERROR

    # LLM calls sit under the node that made them, with model and tokens.
    llm = [s for s in got if s.name.startswith("llm extract_requirements")]
    assert len(llm) == 1
    assert _parent(llm[0], got) is _one(got, "node extract_requirements")
    assert llm[0].attributes is not None
    assert llm[0].attributes["llm.model_name"] == "fake-llm"
    assert "llm.token_count.prompt" in llm[0].attributes

    # An MCP call: client span under the node, and the server's span under the
    # client's, joined through the traceparent in the request's _meta.
    client = _one(got, "mcp tender.get_tender")
    assert _parent(client, got) is _one(got, "node load_tender")
    server = [s for s in got if s.name.startswith("tool ") and s.name.endswith(".get_tender")]
    assert len(server) == 1
    assert _parent(server[0], got) is client

    # Content capture is off by default: no prompts or outputs on spans.
    assert Settings.model_fields["tracing_capture_content"].default is False
    assert not any(s.attributes and "input.value" in s.attributes for s in got)


@pytest.mark.db
async def test_content_is_captured_only_when_switched_on(
    harness: Harness, spans: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core.tracing, "capture_content", lambda: True)
    await harness.start()
    llm = next(s for s in spans.get_finished_spans() if s.name.startswith("llm "))
    assert llm.attributes is not None
    assert "input.value" in llm.attributes and "output.value" in llm.attributes


async def test_a_failing_node_is_an_error_span(spans: InMemorySpanExporter) -> None:
    async def broken(state: dict[str, object]) -> dict[str, object]:
        raise ValueError("boom")

    with pytest.raises(ValueError):
        await traced_node("broken", broken)({})
    (span,) = spans.get_finished_spans()
    assert span.name == "node broken"
    assert span.status.status_code is StatusCode.ERROR
    assert span.events and span.events[0].name == "exception"


def test_an_interrupt_is_not_an_error(spans: InMemorySpanExporter) -> None:
    def pause(state: dict[str, object]) -> dict[str, object]:
        raise GraphInterrupt(())

    with pytest.raises(GraphInterrupt):
        traced_node("pause", pause)({})
    (span,) = spans.get_finished_spans()
    assert span.status.status_code is not StatusCode.ERROR
    assert span.attributes and span.attributes["langgraph.interrupted"] is True


def test_tracing_is_off_without_an_endpoint() -> None:
    assert setup_tracing("test", Settings(tracing_endpoint=None)) is False


def test_otlp_headers_are_parsed_from_the_secret() -> None:
    raw = SecretStr("Authorization=Basic abc==, x-team = scouts")
    assert core.tracing._headers(raw) == {"Authorization": "Basic abc==", "x-team": "scouts"}
    assert core.tracing._headers(None) == {}


def test_wrapped_node_keeps_its_signature() -> None:
    async def node(state: dict[str, object], runtime: uuid.UUID) -> dict[str, object]:
        return {}

    import inspect

    assert list(inspect.signature(traced_node("n", node)).parameters) == ["state", "runtime"]
