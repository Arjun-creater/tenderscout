"""qa_node: answer the person's question from tender passages, with citations.

The answer is shown only if every quote it cites is found on its page by the
citation validator. Otherwise (the model says it isn't there, cites nothing,
or cites a quote that isn't on the page) the answer is replaced with
"Not found in tender." Withholding a plausible but unverified answer is the
point: a bidder acting on an invented clause loses money.

Errors (MCP, LLM) also produce a not-found answer with a note, never a crash:
the run must stay at the decision point, not fail.
"""

import uuid
from typing import Any

from langgraph.runtime import Runtime

from agents.citations import CitationValidator
from agents.context import BidContext
from agents.nodes.passages import retrieve_passages
from agents.prompts import QA
from agents.state import NOT_FOUND_ANSWER, BidState, QACitation, QAItem
from agents.tools import ToolCallError
from core.llm import LLMError

NODE = "qa_node"
QA_BUDGET_TOKENS = 6000
QA_TOP_K = 8


def _withheld(qid: str, question: str, note: str) -> QAItem:
    return QAItem(
        question_id=qid, question=question, found=False, answer=NOT_FOUND_ANSWER, note=note
    )


async def qa_node(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    ctx = runtime.context
    tender = state["tender"]
    human = state["pending_question"]
    question = (human.question or "").strip()
    qid = human.question_id or str(uuid.uuid4())

    try:
        passages = await retrieve_passages(
            ctx.tools,
            tender,
            node=NODE,
            queries=[question],
            budget_tokens=min(QA_BUDGET_TOKENS, ctx.extract_context_tokens),
            top_k=QA_TOP_K,
        )
        if not passages.refs:
            return {"qa": [_withheld(qid, question, "No tender text matched the question.")]}

        result = await ctx.ask(
            NODE,
            QA.spec,
            {
                "title": tender.title,
                "source_ref": tender.source_ref,
                "passages": passages.render(),
                "question": question,
            },
            QA.output,
        )
        out = result.output
        usage = {"llm_usage": [result.usage]}
        if not out.found or not out.answer.strip():
            return {
                "qa": [_withheld(qid, question, "The tender passages don't answer this.")],
                **usage,
            }
        if not out.citations:
            return {"qa": [_withheld(qid, question, "The answer cited no page.")], **usage}

        citations = [
            QACitation(
                passage_ref=c.chunk_ref,
                source_document_id=passages.document_of(c.chunk_ref),
                source_page=max(1, c.source_page),
                source_quote=c.source_quote,
            )
            for c in out.citations
        ]
        citations = await CitationValidator(ctx.tools, tender.tender_id, node=NODE).verify_all(
            citations
        )
    except (ToolCallError, LLMError) as exc:
        return {
            "qa": [
                _withheld(qid, question, f"Could not answer ({type(exc).__name__}); try again.")
            ],
            "errors": [f"{NODE}: {exc}"],
        }

    if not all(c.citation_verified for c in citations):
        # Keep the failed citations for transparency, but not the answer.
        bad = [f"p.{c.source_page}" for c in citations if not c.citation_verified]
        item = _withheld(qid, question, f"Answer withheld: quote not found on {', '.join(bad)}.")
        item.citations = citations
        return {"qa": [item], **usage}

    item = QAItem(
        question_id=qid,
        question=question,
        found=True,
        answer=out.answer.strip(),
        citations=citations,
    )
    return {"qa": [item], **usage}
