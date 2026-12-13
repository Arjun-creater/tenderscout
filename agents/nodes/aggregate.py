"""aggregator: the fan-in point. Runs once, after all four branches finish."""

from typing import Any

from langgraph.runtime import Runtime

from agents.context import BidContext
from agents.criteria import resolve_alternatives
from agents.scoring import assess, manual_results
from agents.state import BidState


async def aggregator(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    results = state.get("results", [])
    # Either/or criteria: keep the option the company meets best, set the
    # others aside (agents/criteria.py). Needs every checker's results, so
    # it happens here, at the fan-in.
    requirements = resolve_alternatives(state.get("requirements", []), results)
    extra = manual_results(requirements, results)
    assessment = assess(
        requirements,
        results + extra,
        state.get("risks", []),
        state.get("llm_usage", []),
        state.get("errors", []),
    )
    # `results` has the add-reducer, so returning `extra` appends it;
    # `requirements` is replaced, so the set-aside options are saved as such.
    return {"requirements": requirements, "results": extra, "assessment": assessment}
