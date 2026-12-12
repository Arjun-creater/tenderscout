"""aggregator: the fan-in point. Runs once, after all four branches finish."""

from typing import Any

from langgraph.runtime import Runtime

from agents.context import BidContext
from agents.scoring import assess, manual_results
from agents.state import BidState


async def aggregator(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    requirements = state.get("requirements", [])
    results = state.get("results", [])
    extra = manual_results(requirements, results)
    assessment = assess(
        requirements,
        results + extra,
        state.get("risks", []),
        state.get("llm_usage", []),
        state.get("errors", []),
    )
    # `results` has the add-reducer, so returning `extra` appends it.
    return {"results": extra, "assessment": assessment}
