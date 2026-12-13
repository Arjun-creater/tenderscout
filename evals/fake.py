"""A "perfect reader" FakeLLM for the eval dataset: `make eval fake=1`.

It answers every prompt the bid graph sends as a flawless model would, using
the labels, but only from what retrieval actually handed it:

- extraction: each active labelled requirement whose quote is in the
  retrieved passages, cited to the passage and page that contain it. A
  requirement whose passage wasn't retrieved is missed, as a real model
  would miss it.
- risks: one high risk if the tender has a high-risk clause and it was retrieved.
- similarity: a past project is similar if its kinds (companies.yaml) overlap
  the requirement's labelled work kinds.

Two uses. It checks the eval harness end to end without spending a token
(ingest, retrieval, MCP, graph, metrics), and its scores are the *ceiling*
set by retrieval and OCR: whatever it misses, no LLM could have found.
"""

import re
from collections.abc import Mapping
from typing import Any

from agents.citations import fuzzy_quote_in_text, normalize, page_slice
from agents.prompts.experience_similarity_v1 import ProjectJudgement, SimilarityOutput
from agents.prompts.extract_requirements_v3 import ExtractedRequirement, ExtractionOutput
from agents.prompts.risk_analysis_v1 import ExtractedRisk, RiskOutput
from agents.state import Severity
from core.llm.fake import FakeLLM
from evals.dataset.author import HARSH
from evals.oracle import CATEGORY
from evals.schema import EvalCompany, ExpectedRequirement, TenderLabel

PASSAGE = re.compile(
    r'<passage ref="(?P<ref>C\d+)" document="(?P<doc>\w+)" file="[^"]*" '
    r'pages="(?P<pages>[\d-]+)">\n(?P<text>.*?)\n</passage>',
    re.S,
)
KINDS_PREFIX = "work kinds: "  # how extraction hands the labelled kinds to similarity


def source_ref(tender_id: str) -> str:
    return f"EVAL/{tender_id}"


def locate(passages: str, quote: str) -> tuple[str, int] | None:
    """(ref, page) of the retrieved passage + page containing `quote`, if any.

    Exact first. Then fuzzy, for scanned pages: OCR changed the text, but a
    careful reader still finds the clause and quotes it cleanly, which is
    what models do too ("4.4" read by OCR, quoted as "4.1"). Whether that
    quote then verifies is up to the product's own citation check.
    """
    want = normalize(quote)
    pages = []
    for m in PASSAGE.finditer(passages):
        first, _, last = m["pages"].partition("-")
        start, end = int(first), int(last or first)
        for page in range(start, end + 1):
            pages.append((m["ref"], page, page_slice(m["text"], start, end, page)))
    for ref, page, text in pages:
        if want in normalize(text):
            return ref, page
    for ref, page, text in pages:
        if fuzzy_quote_in_text(quote, text) is not None:
            return ref, page
    return None


def _extracted(label: ExpectedRequirement, ref: str, page: int) -> ExtractedRequirement:
    return ExtractedRequirement(
        category=CATEGORY[label.kind],
        text=label.text,
        mandatory=label.mandatory,
        chunk_ref=ref,
        source_page=page,
        source_quote=label.quote,
        from_corrigendum=label.document == "corrigendum",
        min_turnover_inr=label.min_turnover_inr,
        turnover_years=label.turnover_years,
        min_net_worth_inr=label.min_net_worth_inr,
        min_similar_projects=label.min_similar_projects,
        min_project_value_inr=label.min_project_value_inr,
        experience_years=label.experience_years,
        government_clients_only=label.government_clients_only,
        similar_work=KINDS_PREFIX + ",".join(label.work_kinds) if label.work_kinds else None,
        doc_type=label.doc_type,
        conflict_group=label.conflict_group,
        alternative_group=label.alternative_group,
        waived_for=list(label.waived_for),
    )


def perfect_reader(tenders: list[TenderLabel], companies: list[EvalCompany]) -> FakeLLM:
    by_ref = {source_ref(t.id): t for t in tenders}
    project_kinds = {p.title: set(p.kinds) for c in companies for p in c.projects}

    def extract(v: Mapping[str, str]) -> ExtractionOutput:
        tender = by_ref[v["source_ref"]]
        found = []
        for label in tender.active:
            if hit := locate(v["passages"], label.quote):
                found.append(_extracted(label, *hit))
        return ExtractionOutput(requirements=found)

    def risks(v: Mapping[str, str]) -> RiskOutput:
        tender = by_ref[v["source_ref"]]
        out: list[ExtractedRisk] = []
        for clause in HARSH.values() if tender.high_risk else []:
            if hit := locate(v["passages"], clause):
                ref, page = hit
                out.append(
                    ExtractedRisk(
                        severity=Severity.HIGH,
                        clause="High-risk term",
                        explanation="Could wipe out the margin or bar future bids.",
                        chunk_ref=ref,
                        source_page=page,
                        source_quote=clause,
                    )
                )
                break
        return RiskOutput(risks=out)

    def similar(v: Mapping[str, str]) -> SimilarityOutput:
        wanted = set(v["similar_work"].removeprefix(KINDS_PREFIX).split(","))
        judgements = []
        for line in v["projects"].splitlines():
            ref, _, data = line.partition(": ")
            title = next((t for t in project_kinds if f'"{t}"' in data), None)
            yes = title is not None and bool(project_kinds[title] & wanted)
            judgements.append(
                ProjectJudgement(project_ref=ref, similar="yes" if yes else "no", reason="labelled")
            )
        return SimilarityOutput(judgements=judgements)

    responses: dict[str, Any] = {
        "extract_requirements": extract,
        "risk_analysis": risks,
        "experience_similarity": similar,
    }
    return FakeLLM(responses)
