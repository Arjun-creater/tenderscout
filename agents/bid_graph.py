"""The bid-analysis graph.

    START -> load_tender -> extract_requirements -> validate_citations
          -> reconcile_requirements   (corrigenda, duplicates, contradictions; no LLM)
          -> [financial_checker | experience_checker | certificate_checker | risk_analyzer]
          -> aggregator -> human_decision  (interrupt: waits for a person)
               question -> qa_node -> human_decision   (ask as often as needed)
               bid      -> [draft_documents | compliance_checklist] -> END
               no_bid   -> END

LangGraph concept, parallel fan-out / fan-in: LangGraph runs in "supersteps".
All nodes whose incoming edges fired in the previous step run together, in
the same step, concurrently (as asyncio tasks here). reconcile_requirements has
edges to four nodes, so all four run at once. The aggregator's edge is a
list of all four (`add_edge([...], "aggregator")`), which means "wait until
every one of them has finished", so it runs exactly once, with every
branch's results already merged into state by the `results` reducer.

The branches are fixed, so plain edges are enough. `Send` (dynamic fan-out,
one task per item) would fit if we ran one checker per requirement.

human_decision routes with `Command(goto=...)` (see agents/nodes/decision.py)
rather than a conditional edge, so it has no outgoing edges here; its return
annotation tells LangGraph the possible targets.

The graph needs a checkpointer to pause: production uses Postgres
(agents/checkpoint.py), tests use InMemorySaver.
"""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from agents.context import BidContext
from agents.nodes.aggregate import aggregator
from agents.nodes.bid_docs import compliance_checklist, draft_documents
from agents.nodes.checkers import certificate_checker, experience_checker, financial_checker
from agents.nodes.decision import human_decision
from agents.nodes.load import (
    extract_requirements,
    load_tender,
    reconcile_requirements,
    validate_citations,
)
from agents.nodes.qa import qa_node
from agents.nodes.risk import risk_analyzer
from agents.state import BidState

PARALLEL_BRANCHES = [
    "financial_checker",
    "experience_checker",
    "certificate_checker",
    "risk_analyzer",
]


BidGraph = CompiledStateGraph[BidState, BidContext, BidState, BidState]


def build_bid_graph(
    checkpointer: BaseCheckpointSaver | None = None,  # type: ignore[type-arg]
) -> BidGraph:
    g = StateGraph(BidState, context_schema=BidContext)

    g.add_node("load_tender", load_tender)
    g.add_node("extract_requirements", extract_requirements)
    g.add_node("validate_citations", validate_citations)
    g.add_node("reconcile_requirements", reconcile_requirements)
    g.add_node("financial_checker", financial_checker)
    g.add_node("experience_checker", experience_checker)
    g.add_node("certificate_checker", certificate_checker)
    g.add_node("risk_analyzer", risk_analyzer)
    g.add_node("aggregator", aggregator)
    g.add_node("human_decision", human_decision)
    g.add_node("qa_node", qa_node)
    g.add_node("draft_documents", draft_documents)
    g.add_node("compliance_checklist", compliance_checklist)

    g.add_edge(START, "load_tender")
    g.add_edge("load_tender", "extract_requirements")
    g.add_edge("extract_requirements", "validate_citations")
    g.add_edge("validate_citations", "reconcile_requirements")
    for branch in PARALLEL_BRANCHES:
        g.add_edge("reconcile_requirements", branch)  # fan-out
    g.add_edge(PARALLEL_BRANCHES, "aggregator")  # fan-in: waits for all four
    g.add_edge("aggregator", "human_decision")
    g.add_edge("qa_node", "human_decision")  # back to the decision point
    g.add_edge("draft_documents", END)
    g.add_edge("compliance_checklist", END)

    return g.compile(checkpointer=checkpointer)
