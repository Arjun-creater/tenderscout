"""human_decision: the graph stops here until a person decides.

LangGraph concept, interrupt: calling `interrupt(payload)` inside a node
saves the graph's state to the checkpointer and stops the run; the payload
is what the caller sees as "why we stopped". Nothing is held in memory: the
worker process can exit and the run can wait for days. Later, invoking the
graph on the same thread_id with `Command(resume=value)` reruns this node
from its first line, and this time `interrupt()` returns `value` instead of
stopping. That rerun is why nothing with side effects may come before the
interrupt() call: it would happen twice.

LangGraph concept, Command: a node can return `Command(goto=..., update=...)`
to both update state and choose the next node(s), instead of a separate
conditional edge. The return annotation lists the possible targets so the
graph can be drawn and validated. `goto` with a list fans out in parallel.
"""

from typing import Literal

from langgraph.types import Command, interrupt

from agents.state import BidState, Decision, HumanInput
from db.models.enums import HumanDecision

NODE = "human_decision"

Next = Literal["qa_node", "draft_documents", "compliance_checklist", "__end__"]


def human_decision(state: BidState) -> Command[Next]:
    assessment = state.get("assessment")
    raw = interrupt(
        {
            "awaiting": "decision",
            "recommendation": assessment.recommendation if assessment else None,
            "score": assessment.score if assessment else None,
            "questions_answered": len(state.get("qa", [])),
        }
    )
    # Validated again here (the API validated it too): the resume value comes
    # through a queue and the graph must not trust its shape.
    human = HumanInput.model_validate(raw)

    if human.action == "question":
        if not human.question or not human.question.strip():
            raise ValueError("a question resume needs a non-empty question")
        return Command(goto="qa_node", update={"pending_question": human})

    decision = Decision(decision=HumanDecision(human.action), by=human.by, note=human.note)
    if decision.decision is HumanDecision.BID:
        # Fan-out: both run in the same step, in parallel; both then go to END.
        return Command(
            goto=["draft_documents", "compliance_checklist"], update={"decision": decision}
        )
    return Command(goto="__end__", update={"decision": decision})  # "__end__" is END
