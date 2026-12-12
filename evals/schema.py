"""The label format of the eval dataset (evals/dataset/).

One YAML file per tender holds both the tender's text (rendered into PDFs by
evals/render.py) and the answers: the eligibility requirements a careful
reader would extract, where each is stated, and the verdict each of the
three eval companies should get. Keeping text and labels in one file means
they can't drift apart.

Requirements are labelled by *kind* (turnover, net_worth, experience,
certificate:<doc type>, technical, other) rather than by wording, because
that is what the eval pairs predictions on: wording varies run to run, the
criterion doesn't. See evals/metrics.py.
"""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from db.models.enums import ClientType, CompanyDocType, MsmeCategory, Recommendation

DATASET = Path(__file__).parent / "dataset"
DocKind = Literal["main", "annexure", "corrigendum"]
CompanyKey = Literal["strong", "medium", "weak"]
COMPANY_KEYS: tuple[CompanyKey, ...] = ("strong", "medium", "weak")


# --- the tender text -------------------------------------------------------------


class Block(BaseModel):
    type: Literal["heading", "para", "table"]
    text: str = ""
    widths: list[int] = Field(default_factory=list, description="Table column widths, points.")
    rows: list[list[str]] = Field(default_factory=list)


class Page(BaseModel):
    blocks: list[Block]
    scanned: bool = Field(
        default=False, description="Rendered as an image with no text layer: must be OCR'd."
    )
    noisy: bool = Field(
        default=False, description="A poor scan: skewed, speckled, lower resolution."
    )


class TenderDocument(BaseModel):
    kind: DocKind
    pages: list[Page]


# --- the answers -----------------------------------------------------------------

ReqKind = Literal["turnover", "net_worth", "experience", "certificate", "technical", "other"]


class ExpectedRequirement(BaseModel):
    id: str
    kind: ReqKind
    text: str = Field(description="The criterion in plain words, for the report.")
    document: DocKind
    page: int = Field(ge=1, description="1-based page within `document`.")
    quote: str = Field(description="Words on that page that state it (a table cell, for tables).")
    mandatory: bool = True
    superseded: bool = Field(
        default=False, description="Replaced by a corrigendum: a correct analysis drops it."
    )
    conflict_group: str | None = Field(
        default=None, description="Same label on every version of a self-contradicting criterion."
    )
    alternative_group: str | None = Field(
        default=None,
        description="Same label on criteria the tender offers as alternatives "
        "(e.g. 3 orders of 40% OR 2 of 50%): meeting any one of them is enough.",
    )
    waived_for: list[MsmeCategory] = Field(
        default_factory=list,
        description="MSE categories exempt from this criterion if they hold a valid Udyam "
        "certificate (a common relaxation in Indian public procurement).",
    )
    # Parameters, as in agents.state.Requirement. Only the relevant ones are set.
    min_turnover_inr: int | None = None
    turnover_years: int | None = None
    min_net_worth_inr: int | None = None
    min_similar_projects: int | None = None
    min_project_value_inr: int | None = None
    experience_years: int | None = None
    government_clients_only: bool = False
    work_kinds: list[str] = Field(
        default_factory=list, description="Experience: which project kinds count as similar."
    )
    doc_type: CompanyDocType | None = None

    @property
    def key(self) -> str:
        """What the eval pairs on: e.g. 'turnover', 'certificate:iso'."""
        return f"certificate:{self.doc_type}" if self.kind == "certificate" else self.kind

    @model_validator(mode="after")
    def _params_fit_kind(self) -> "ExpectedRequirement":
        need = {
            "turnover": self.min_turnover_inr,
            "net_worth": self.min_net_worth_inr,
            "experience": self.min_similar_projects,
            "certificate": self.doc_type,
        }
        if self.kind in need and need[self.kind] is None:
            raise ValueError(f"{self.id}: a {self.kind} requirement needs its parameter")
        if self.kind == "experience" and not self.work_kinds:
            raise ValueError(f"{self.id}: say which project kinds count as similar")
        return self


class TenderLabel(BaseModel):
    id: str
    suite: Literal["core", "hard"] = Field(
        default="core", description="hard: long documents, poor scans and reading traps."
    )
    title: str
    organization: str
    value_inr: int | None
    deadline_days: int = Field(gt=0, description="Bid deadline, days after the eval run.")
    tests: str = Field(description="What this tender is designed to test.")
    documents: list[TenderDocument]
    requirements: list[ExpectedRequirement]
    high_risk: bool = Field(
        description="Has a clause the risk policy calls high (e.g. blacklisting, "
        "termination without compensation, penalties above 10%)."
    )
    expected: dict[CompanyKey, Recommendation]

    @property
    def active(self) -> list[ExpectedRequirement]:
        return [r for r in self.requirements if not r.superseded]

    def document(self, kind: DocKind) -> TenderDocument:
        return next(d for d in self.documents if d.kind == kind)

    @model_validator(mode="after")
    def _consistent(self) -> "TenderLabel":
        ids = [r.id for r in self.requirements]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.id}: duplicate requirement ids")
        kinds = [d.kind for d in self.documents]
        for r in self.requirements:
            if r.document not in kinds:
                raise ValueError(f"{self.id}/{r.id}: no {r.document} document")
            if r.page > len(self.document(r.document).pages):
                raise ValueError(f"{self.id}/{r.id}: page {r.page} is past the end")
        if set(self.expected) != set(COMPANY_KEYS):
            raise ValueError(f"{self.id}: expected verdicts for {COMPANY_KEYS}")
        return self


# --- the companies ----------------------------------------------------------------


class EvalDocument(BaseModel):
    doc_type: CompanyDocType
    title: str
    valid_days: int | None = Field(
        default=None, description="Valid until today + this many days (negative: expired)."
    )


class EvalProject(BaseModel):
    title: str
    client_name: str
    client_type: ClientType
    value_inr: int
    ended_days_ago: int
    kinds: list[str] = Field(description="What work it was; matched to an experience label.")
    certificate: bool = Field(description="Completion certificate on file.")


class EvalCompany(BaseModel):
    key: CompanyKey
    name: str
    gstin: str
    state: str
    msme_category: MsmeCategory
    turnover: dict[str, int] = Field(description="Financial year -> rupees.")
    net_worth_inr: int
    sectors: list[str]
    documents: list[EvalDocument]
    projects: list[EvalProject]


# --- loading ----------------------------------------------------------------------


def load_tenders(root: Path = DATASET) -> list[TenderLabel]:
    return [
        TenderLabel.model_validate(yaml.safe_load(p.read_text()))
        for p in sorted((root / "tenders").glob("T*.yaml"))
    ]


def load_companies(root: Path = DATASET) -> dict[CompanyKey, EvalCompany]:
    raw = yaml.safe_load((root / "companies.yaml").read_text())
    companies = [EvalCompany.model_validate(c) for c in raw["companies"]]
    return {c.key: c for c in companies}
