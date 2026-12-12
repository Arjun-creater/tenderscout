"""A scripted reranker for the matching tests: scores like a careful model.

It reads the tender cards actually rendered into the prompt (so tests use the
real card format and refs) and scores by what the work is: IT hardware and
electrical installation high, everything else low.
"""

import re
from collections.abc import Callable, Mapping

from agents.prompts.match_rerank_v1 import RerankOutput, TenderScore
from core.llm.fake import FakeLLM

CARD = re.compile(r'<tender ref="(?P<ref>T\d+)">\nTitle: (?P<title>[^\n]*)')
FIT = re.compile(
    r"laptop|desktop|computer|ups\b|server|network|lan\b|cctv|printer|electrical|led\b", re.I
)


def cards(prompt_tenders: str) -> dict[str, str]:
    """ref -> title, from the rendered `tenders` variable."""
    return {m["ref"]: m["title"] for m in CARD.finditer(prompt_tenders)}


def careful_rerank(variables: Mapping[str, str]) -> RerankOutput:
    scores = []
    for ref, title in cards(variables["tenders"]).items():
        fit = bool(FIT.search(title)) and "pole shifting" not in title
        scores.append(
            TenderScore(
                tender_ref=ref,
                score=85 if fit else 15,
                reason=f"{'Core' if fit else 'Not its'} line of work: {title[:40]}",
                concerns=["Order larger than past projects"] if "rate contract" in title else [],
            )
        )
    return RerankOutput(scores=scores)


def skipping(refs_to_skip: set[str]) -> Callable[[Mapping[str, str]], RerankOutput]:
    """A model that leaves some cards out and invents one ref."""

    def respond(variables: Mapping[str, str]) -> RerankOutput:
        out = careful_rerank(variables)
        kept = [s for s in out.scores if s.tender_ref not in refs_to_skip]
        kept.append(TenderScore(tender_ref="T99", score=100, reason="hallucinated", concerns=[]))
        return RerankOutput(scores=kept)

    return respond


def match_llm(**overrides: Callable[[Mapping[str, str]], object]) -> FakeLLM:
    responses: dict[str, object] = {"match_rerank": careful_rerank}
    responses.update(overrides)
    return FakeLLM(responses)  # type: ignore[arg-type]
