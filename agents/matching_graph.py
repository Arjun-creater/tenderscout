"""The daily matching graph: which new tenders should this company look at?

    START -> load_company -> screen -> rerank -> END

The funnel, cheapest first:
  1. SQL filters (screen, free): open, enough days left, in the company's
     states, value within reach, not already scored.
  2. Embedding similarity (screen, cheap): profile vs listing / best chunk.
  3. LLM rerank (rerank, paid): only the top `top_k` (20), in one call.

A straight line, so no reducers or fan-out are needed, and no checkpointer:
a run takes seconds and is safe to repeat (already-scored tenders are
skipped), so a crashed run is simply run again. The runner
(agents/match_runner.py) saves matches and the run's cost record.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agents.context import MatchContext
from agents.nodes.matching import load_company, rerank, screen
from agents.state import MatchState
from agents.traced import traced_node

MatchGraph = CompiledStateGraph[MatchState, MatchContext, MatchState, MatchState]


def build_matching_graph() -> MatchGraph:
    g = StateGraph(MatchState, context_schema=MatchContext)
    g.add_node("load_company", traced_node("load_company", load_company))
    g.add_node("screen", traced_node("screen", screen))
    g.add_node("rerank", traced_node("rerank", rerank))
    g.add_edge(START, "load_company")
    g.add_edge("load_company", "screen")
    g.add_edge("screen", "rerank")
    g.add_edge("rerank", END)
    return g.compile()
