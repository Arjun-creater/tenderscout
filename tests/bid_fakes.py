"""Scripted FakeLLM answers for the bid-analysis graph, on the demo tender.

The fakes behave like a careful model: they find the passage that contains
the clause (by its text, in the rendered prompt) and cite that passage's ref
and page. So tests exercise the real ref -> document mapping and the real
citation validator, not hard-coded ids.
"""

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from agents.citations import normalize, page_slice
from agents.prompts.draft_documents_v1 import Draft, DraftOutput
from agents.prompts.experience_similarity_v1 import ProjectJudgement, SimilarityOutput
from agents.prompts.extract_requirements_v3 import ExtractedRequirement, ExtractionOutput
from agents.prompts.qa_v1 import AnswerCitation, QAOutput
from agents.prompts.risk_analysis_v1 import ExtractedRisk, RiskOutput
from agents.state import RequirementCategory, Severity
from core.llm.fake import FakeLLM, Responder
from db.models.enums import CompanyDocType

PASSAGE = re.compile(
    r'<passage ref="(?P<ref>C\d+)" document="(?P<doc>\w+)" file="[^"]*" '
    r'pages="(?P<pages>[\d-]+)">\n(?P<text>.*?)\n</passage>',
    re.S,
)


def locate(passages: str, quote: str) -> tuple[str, int]:
    """(ref, page) of the passage + page that contains `quote`."""
    want = normalize(quote)
    for m in PASSAGE.finditer(passages):
        first, _, last = m["pages"].partition("-")
        start, end = int(first), int(last or first)
        for page in range(start, end + 1):
            if want in normalize(page_slice(m["text"], start, end, page)):
                return m["ref"], page
    raise AssertionError(f"quote not in any passage: {quote!r}")


def requirement(
    passages: str, quote: str, category: RequirementCategory, text: str, **params: Any
) -> ExtractedRequirement:
    ref, page = locate(passages, quote)
    fields: dict[str, Any] = {
        "min_turnover_inr": None,
        "turnover_years": None,
        "min_net_worth_inr": None,
        "min_similar_projects": None,
        "min_project_value_inr": None,
        "experience_years": None,
        "government_clients_only": False,
        "similar_work": None,
        "doc_type": None,
        "mandatory": True,
        "from_corrigendum": False,
        "conflict_group": None,
        "alternative_group": None,
        "waived_for": [],
    }
    fields.update(params)
    return ExtractedRequirement(
        category=category,
        text=text,
        chunk_ref=ref,
        source_page=page,
        source_quote=quote,
        **fields,
    )


# Quotes exactly as in tests/fixtures (line breaks in the PDF are fine: the
# validator normalises whitespace).
Q_TURNOVER_CORR = (
    "Minimum average annual turnover of the bidder during the last three financial years "
    "shall be Rs. 40 Lakhs"
)
Q_EXPERIENCE = (
    "at least two similar supply orders of value not less than Rs. 20 Lakhs each for any "
    "Central or State Government department or PSU"
)
Q_CERTS = "The bidder must hold a valid ISO 9001 certificate and a valid GST registration."
Q_UDYAM = "Micro and Small Enterprises registered with Udyam are exempted from EMD"
Q_SERVICE_CENTRE = "Service centre in the state"
Q_TURNOVER_ANNEXURE = "Rs. 2 Crore (last 3 financial years)"
Q_LD = (
    "Liquidated damages at 0.5% of the order value per week of delay, subject to a maximum of 10%"
)
Q_TERMINATE = "The Buyer may terminate the contract without compensation"


def desktops_extraction(variables: Mapping[str, str]) -> ExtractionOutput:
    """A correct extraction of DEMO-DESKTOPS-2026 (corrigendum applied)."""
    p = variables["passages"]
    return ExtractionOutput(
        requirements=[
            requirement(
                p, Q_TURNOVER_CORR, RequirementCategory.FINANCIAL,
                "Average annual turnover of at least Rs. 40 lakh over the last 3 FY.",
                min_turnover_inr=4_000_000, turnover_years=3, from_corrigendum=True,
            ),
            requirement(
                p, Q_EXPERIENCE, RequirementCategory.EXPERIENCE,
                "Two similar government supply orders of at least Rs. 20 lakh each in 3 years.",
                min_similar_projects=2, min_project_value_inr=2_000_000, experience_years=3,
                government_clients_only=True, similar_work="supply of computer hardware",
            ),
            requirement(
                p, Q_CERTS, RequirementCategory.CERTIFICATE, "Valid ISO 9001 certificate.",
                doc_type=CompanyDocType.ISO,
            ),
            requirement(
                p, Q_CERTS, RequirementCategory.CERTIFICATE, "Valid GST registration.",
                doc_type=CompanyDocType.GST,
            ),
            requirement(
                p, Q_UDYAM, RequirementCategory.CERTIFICATE,
                "Udyam registration to claim EMD exemption.",
                doc_type=CompanyDocType.UDYAM, mandatory=False,
            ),
            requirement(
                p, Q_SERVICE_CENTRE, RequirementCategory.TECHNICAL,
                "A service centre in the state.",
            ),
        ]
    )  # fmt: skip


def desktops_risks(variables: Mapping[str, str]) -> RiskOutput:
    p = variables["passages"]
    out = []
    for quote, severity, clause in [
        (Q_LD, Severity.MEDIUM, "Liquidated damages"),
        (Q_TERMINATE, Severity.HIGH, "Termination without compensation"),
    ]:
        ref, page = locate(p, quote)
        out.append(
            ExtractedRisk(
                severity=severity,
                clause=clause,
                explanation="Can erase the margin on the order.",
                chunk_ref=ref,
                source_page=page,
                source_quote=quote,
            )
        )
    return RiskOutput(risks=out)


def similarity(verdicts: Mapping[str, str]) -> Callable[[Mapping[str, str]], SimilarityOutput]:
    """Judge projects by a word in their title, e.g. {"desktop": "yes", "UPS": "no"}."""

    def answer(variables: Mapping[str, str]) -> SimilarityOutput:
        judgements = []
        for line in variables["projects"].splitlines():
            ref, _, data = line.partition(": ")
            verdict = next((v for word, v in verdicts.items() if word in data), "no")
            judgements.append(
                ProjectJudgement(project_ref=ref, similar=verdict, reason=f"matched {verdict}")
            )
        return SimilarityOutput(judgements=judgements)

    return answer


# --- Phase 5: questions and drafts ----------------------------------------------------


def qa_answer(quote: str, answer: str) -> Callable[[Mapping[str, str]], QAOutput]:
    """A model that answers and cites the passage really containing `quote`."""

    def respond(variables: Mapping[str, str]) -> QAOutput:
        ref, page = locate(variables["passages"], quote)
        cite = AnswerCitation(chunk_ref=ref, source_page=page, source_quote=quote)
        return QAOutput(found=True, answer=answer, citations=[cite])

    return respond


def qa_fabricated(variables: Mapping[str, str]) -> QAOutput:
    """A confident answer whose quote appears nowhere in the tender."""
    ref = PASSAGE.search(variables["passages"])
    assert ref is not None
    cite = AnswerCitation(
        chunk_ref=ref["ref"],
        source_page=1,
        source_quote="Payment shall be released within 7 days of delivery",
    )
    return QAOutput(found=True, answer="You are paid within 7 days.", citations=[cite])


def qa_not_found(variables: Mapping[str, str]) -> QAOutput:
    return QAOutput(found=False, answer="", citations=[])


def demo_drafts(variables: Mapping[str, str]) -> DraftOutput:
    """Drafts that use only the facts given, with a gap left for the signatory."""
    company = json.loads(variables["company"])
    return DraftOutput(
        documents=[
            Draft(
                kind="cover_letter",
                title="Covering letter",
                body=f"To {variables['organization']}\n\nSub: Bid for {variables['source_ref']}\n\n"
                f"{company['name']} (GSTIN {company['gstin']}) submits its bid.\n\n"
                "[FILL: authorised signatory name], [FILL: date]",
            ),
            Draft(
                kind="compliance_statement",
                title="Compliance statement",
                body="| Requirement | Position |\n|---|---|\n| Turnover | Complies (tender p. 1) |",
            ),
            Draft(
                kind="declaration",
                title="Declaration: not blacklisted",
                body=f"{company['name']} has not been blacklisted. [FILL: signature]",
            ),
        ]
    )


def demo_llm(**overrides: Responder) -> FakeLLM:
    responses: dict[str, Responder] = {
        "extract_requirements": desktops_extraction,
        "experience_similarity": similarity({"desktop": "yes", "UPS": "yes"}),
        "risk_analysis": desktops_risks,
        "qa": qa_answer(Q_LD, "0.5% of the order value per week of delay, up to 10%."),
        "draft_documents": demo_drafts,
    }
    responses.update(overrides)
    return FakeLLM(responses)
