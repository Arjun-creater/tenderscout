"""State of the bid-analysis graph, and the domain models it carries.

LangGraph concept, state + reducers: the graph holds one state object
(`BidState`). A node never mutates it; it returns a dict of just the keys it
changed, and LangGraph merges that in. By default a key is overwritten. A key
annotated `Annotated[list[X], operator.add]` is *appended to* instead, which
is what lets the four checkers run in parallel and all write `results`: each
returns its own list and LangGraph concatenates them. Without the reducer,
two branches writing the same key in one step is an error (InvalidUpdateError).

The state is checkpointed (serialised) after every step, so it holds plain
data only: ids and Pydantic models, never clients or sessions. Those are
passed separately as runtime context (see agents/context.py).
"""

import operator
import uuid
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Required, TypedDict

from pydantic import BaseModel, Field

from core.llm import Usage
from db.models.enums import CompanyDocType, HumanDecision, MsmeCategory, Recommendation
from mcp_servers.tender_mcp.schemas import ScreenResult, TenderDetail


class RequirementCategory(StrEnum):
    FINANCIAL = "financial"  # turnover, net worth
    EXPERIENCE = "experience"  # past similar work
    CERTIFICATE = "certificate"  # registrations, certificates, documents to upload
    TECHNICAL = "technical"  # eligibility the system can't check (e.g. local office)
    OTHER = "other"


class CheckStatus(StrEnum):
    MET = "met"
    NOT_MET = "not_met"
    MISSING_DOC = "missing_doc"  # would be met, but a document is missing or expired
    UNCLEAR = "unclear"  # couldn't decide automatically; a person must look


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Cited(BaseModel):
    """Anything that claims "the tender says X" carries where it says it.

    `citation_verified` is set by the citation validator (agents/citations.py):
    None = not checked yet, False = the quote is NOT on that page (the claim
    must not be trusted), True = quote found verbatim (after normalising).
    """

    source_document_id: uuid.UUID | None = Field(
        description="Tender document the quote is from; None if the model cited an unknown chunk."
    )
    source_page: int = Field(ge=1, description="1-based page, as shown in a PDF viewer.")
    source_quote: str
    citation_verified: bool | None = None
    # How it was verified (agents/citations.py): "exact", or "ocr_fuzzy" on a
    # scanned page, with the similarity in percent. None = not verified.
    citation_match: Literal["exact", "ocr_fuzzy"] | None = None
    citation_similarity: float | None = None


class Requirement(Cited):
    id: str = Field(description="Stable within one analysis: R1, R2, ...")
    category: RequirementCategory
    text: str = Field(description="The requirement in one plain sentence.")
    mandatory: bool = True
    from_corrigendum: bool = Field(
        default=False, description="Stated or changed by a corrigendum (overrides the original)."
    )
    # Typed parameters, so checkers compare numbers in code instead of asking
    # an LLM "is 53 lakh more than 40 lakh?". Only the relevant ones are set.
    min_turnover_inr: int | None = None
    turnover_years: int | None = None
    min_net_worth_inr: int | None = None
    min_similar_projects: int | None = None
    min_project_value_inr: int | None = None
    experience_years: int | None = None
    government_clients_only: bool = False
    similar_work: str | None = None
    doc_type: CompanyDocType | None = None
    # Extraction v3 (agents/criteria.py). Defaults keep older checkpoints loadable.
    alternative_group: str | None = Field(
        default=None,
        description="Same label on each option of an either/or criterion; only one is needed.",
    )
    waived_for: list[MsmeCategory] = Field(
        default_factory=list,
        description="Enterprise categories exempt from this criterion with a Udyam registration.",
    )
    # Set by reconcile_requirements (agents/reconcile.py), after the citation
    # check. All default to "nothing found", so older checkpoints still load.
    conflict_label: str | None = Field(
        default=None, description="The model's label for a clash it saw (extraction v2)."
    )
    superseded_by: str | None = Field(
        default=None,
        description="Id of the requirement that replaces this one (a corrigendum's "
        "amendment, or the first copy of a duplicate). Not checked or scored.",
    )
    superseded_reason: str | None = None
    conflicts_with: list[str] = Field(
        default_factory=list,
        description="Ids of requirements that state the same criterion differently, "
        "with no corrigendum to settle it.",
    )

    @property
    def active(self) -> bool:
        return self.superseded_by is None


def active_requirements(requirements: list[Requirement]) -> list[Requirement]:
    return [r for r in requirements if r.active]


class Evidence(BaseModel):
    source: Literal["tender", "company"]
    description: str
    ref: str | None = Field(default=None, description="Company document/project id, or page.")


Checker = Literal["financial", "experience", "certificate", "manual"]


class CheckResult(BaseModel):
    requirement_id: str
    checker: Checker
    status: CheckStatus
    reason: str
    evidence: list[Evidence] = Field(default_factory=list)
    # Copied from the requirement, so a result is self-contained when shown alone.
    source_document_id: uuid.UUID | None
    source_page: int
    source_quote: str
    missing_doc_type: CompanyDocType | None = None

    @classmethod
    def for_requirement(
        cls, req: Requirement, checker: Checker, status: CheckStatus, reason: str, **kw: object
    ) -> "CheckResult":
        return cls(
            requirement_id=req.id,
            checker=checker,
            status=status,
            reason=reason,
            source_document_id=req.source_document_id,
            source_page=req.source_page,
            source_quote=req.source_quote,
            **kw,
        )


class Risk(Cited):
    id: str = Field(description="K1, K2, ...")
    severity: Severity
    clause: str = Field(description="Short name, e.g. 'Liquidated damages'.")
    explanation: str = Field(description="Why it matters to a small bidder, in one or two lines.")


class MissingDocument(BaseModel):
    doc_type: CompanyDocType
    requirement_id: str
    reason: str


class Assessment(BaseModel):
    """The aggregator's output. A recommendation, never a decision."""

    score: float = Field(ge=0, le=100, description="Weighted share of requirements met.")
    recommendation: Recommendation
    reasons: list[str] = Field(description="Why this recommendation, most important first.")
    status_counts: dict[str, int]
    missing_documents: list[MissingDocument]
    unverified_citations: list[str] = Field(description="Requirement/risk ids whose quote failed.")
    high_risks: list[str]
    llm_cost_usd: float
    summary: str
    # Phase 5.1. Defaults keep older stored assessments loadable.
    conflicts: list[list[str]] = Field(
        default_factory=list, description="Groups of requirement ids that contradict each other."
    )
    superseded: list[str] = Field(
        default_factory=list, description="Requirement ids replaced by another; not scored."
    )


# --- Phase 5: the human decision and what follows it ------------------------------

NOT_FOUND_ANSWER = "Not found in tender."


class HumanInput(BaseModel):
    """What a person sends when the graph is paused at human_decision.

    It is the value passed to `Command(resume=...)`, so it arrives as plain
    JSON from the API (via the worker) and is validated again here.
    """

    action: Literal["bid", "no_bid", "question"]
    by: str | None = Field(default=None, max_length=255, description="Who acted (free text).")
    note: str | None = Field(default=None, max_length=2000)
    question: str | None = Field(default=None, max_length=1000)
    question_id: str | None = None


class Decision(BaseModel):
    decision: HumanDecision
    by: str | None
    note: str | None


class QACitation(Cited):
    passage_ref: str


class QAItem(BaseModel):
    """One answered question. `found` is True only if every cited quote was
    verified on its page; otherwise the answer is NOT_FOUND_ANSWER."""

    question_id: str
    question: str
    found: bool
    answer: str
    citations: list[QACitation] = Field(default_factory=list)
    note: str | None = Field(default=None, description="Why an answer was withheld, if it was.")


class ChecklistStatus(StrEnum):
    READY = "ready"  # requirement met, evidence on file
    ACTION_NEEDED = "action_needed"  # something to arrange before submitting
    BLOCKER = "blocker"  # a mandatory requirement is not met
    CHECK_MANUALLY = "check_manually"  # the system couldn't decide


class ChecklistItem(BaseModel):
    id: str = Field(description="L1, L2, ...")
    kind: Literal["requirement", "submission", "risk"]
    item: str
    status: ChecklistStatus
    action: str | None = None
    requirement_id: str | None = None
    source_page: int | None = None
    doc_type: CompanyDocType | None = None


DraftKind = Literal["cover_letter", "compliance_statement", "declaration"]


class DraftDocument(BaseModel):
    """A draft for a person to complete and sign; never submitted as is."""

    kind: DraftKind
    title: str
    body: str = Field(description="Markdown.")
    placeholders: list[str] = Field(description="[FILL: ...] gaps a person must complete.")
    unsupported_facts: list[str] = Field(
        description="Identifiers or amounts in the draft that match neither the company "
        "profile nor the tender: check them before use."
    )
    compliance_issues: list[str] = Field(
        default_factory=list,
        description="Claims of compliance the check results don't support: fix before signing.",
    )


class BidState(TypedDict, total=False):
    # Input
    analysis_id: Required[uuid.UUID]
    run_id: Required[str]
    company_id: Required[uuid.UUID]
    tender_id: Required[uuid.UUID]
    # load_tender
    tender: TenderDetail
    # extract_requirements, then validate_citations (overwrites with verified flags)
    requirements: list[Requirement]
    # The four parallel branches. Reducer: lists are concatenated.
    results: Annotated[list[CheckResult], operator.add]
    risks: list[Risk]  # only risk_analyzer writes it: no reducer needed
    # Bookkeeping written by many nodes
    llm_usage: Annotated[list[Usage], operator.add]
    errors: Annotated[list[str], operator.add]
    # aggregator
    assessment: Assessment
    # human_decision (from the resume value) and what follows it
    pending_question: HumanInput  # set when the person asked a question; qa_node reads it
    qa: Annotated[list[QAItem], operator.add]
    decision: Decision
    checklist: list[ChecklistItem]
    drafts: list[DraftDocument]


# --- The matching graph (agents/matching_graph.py) ------------------------------------


class ScoredMatch(BaseModel):
    """A tender that reached the reranker, with both funnel scores."""

    tender_id: uuid.UUID
    source_ref: str
    title: str
    embedding_score: float
    llm_score: int | None = Field(description="None if the rerank call failed or skipped it.")
    reason: str | None = None
    concerns: list[str] = Field(default_factory=list)


class MatchState(TypedDict, total=False):
    run_id: Required[str]
    company_id: Required[uuid.UUID]
    # load_company
    profile_text: str
    company_card: str  # what the reranker sees about the company
    states: list[str]
    max_value: Decimal | None
    min_value: Decimal | None
    exclude_tender_ids: list[uuid.UUID]
    # screen (the cheap stages, via tender-mcp)
    screen: ScreenResult
    # rerank
    scored: list[ScoredMatch]
    prompt_chars: dict[str, int]  # {"fixed": n, "cards": n}: for the baseline estimate
    llm_usage: Annotated[list[Usage], operator.add]
    errors: Annotated[list[str], operator.add]
