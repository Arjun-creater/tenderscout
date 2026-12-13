"""One span per graph node, added where the graph is built.

LangGraph calls a node with the arguments its signature asks for (`state`,
and `runtime` if declared). functools.wraps keeps that signature and the
return annotation (human_decision's `Command[Literal[...]]`, which LangGraph
reads to draw the graph), so a wrapped node is called exactly as before.
"""

import functools
import inspect
from collections.abc import Callable
from typing import Any

from langgraph.errors import GraphBubbleUp
from opentelemetry.trace import Span, Status, StatusCode

from core.tracing import CHAIN, KIND, tracer


def traced_node[F: Callable[..., Any]](name: str, fn: F) -> F:
    def start() -> Any:
        return tracer.start_as_current_span(
            f"node {name}",
            attributes={KIND: CHAIN, "langgraph.node": name},
            record_exception=False,
            set_status_on_exception=False,
        )

    def failed(span: Span, exc: BaseException) -> None:
        # interrupt() raises GraphInterrupt (a GraphBubbleUp) to pause the run
        # for a person: a normal outcome, not an error.
        if isinstance(exc, GraphBubbleUp):
            span.set_attribute("langgraph.interrupted", True)
            return
        span.record_exception(exc)
        span.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))

    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            with start() as span:
                try:
                    return await fn(*args, **kwargs)
                except BaseException as exc:
                    failed(span, exc)
                    raise

        return async_wrapper  # type: ignore[return-value]

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with start() as span:
            try:
                return fn(*args, **kwargs)
            except BaseException as exc:
                failed(span, exc)
                raise

    return wrapper  # type: ignore[return-value]
