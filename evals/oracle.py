"""Expected verdicts: what the system *should* recommend on a perfect reading.

The expected verdict for (tender, company) isn't typed in by hand. It is
computed by running the system's own deterministic parts on the labels:

  labelled requirements  ->  agents.nodes.checkers (financial, certificate,
                             experience decision)  ->  agents.scoring.assess

The oracle replaces only what an LLM does in a real run: reading the tender
(the labels are the perfect extraction), judging whether a past project is
"similar work" (the labels say which project kinds count) and rating risks
(a tender labelled high_risk gets one high risk).

Two rules come from procurement practice, not from the checkers (the hard
suite uses them, and the pipeline doesn't yet implement them):
- waived_for: Micro/Small enterprises holding a valid Udyam certificate are
  exempt from that criterion, so it counts as met;
- alternative_group: options ("A or B or C"): the best-met option counts and
  the others are set aside, like criteria a corrigendum replaced.

Why: verdict accuracy then measures the LLM steps (did it read the tender
right, did it judge similarity right), not disagreements about policy. If the
policy in agents/scoring.py changes, the expected verdicts change with it;
tests/test_eval_dataset.py notices and the YAML has to be regenerated
deliberately.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from agents.nodes.checkers import check_certificate, check_financial, decide_experience
from agents.prompts.experience_similarity_v1 import ProjectJudgement
from agents.scoring import assess
from agents.state import (
    Assessment,
    Checker,
    CheckResult,
    CheckStatus,
    Requirement,
    RequirementCategory,
    Risk,
    Severity,
)
from db.models.enums import ClientType, Recommendation
from evals.schema import EvalCompany, ExpectedRequirement, TenderLabel
from mcp_servers.company_mcp.schemas import (
    CompanyDocumentInfo,
    CompanyProfile,
    FinancialYearTurnover,
    PastProjectInfo,
)

CHECKER: dict[str, Checker] = {
    "turnover": "financial",
    "net_worth": "financial",
    "experience": "experience",
    "certificate": "certificate",
}
CATEGORY = {
    "turnover": RequirementCategory.FINANCIAL,
    "net_worth": RequirementCategory.FINANCIAL,
    "experience": RequirementCategory.EXPERIENCE,
    "certificate": RequirementCategory.CERTIFICATE,
    "technical": RequirementCategory.TECHNICAL,
    "other": RequirementCategory.OTHER,
}


def as_requirement(label: ExpectedRequirement, tender: TenderLabel) -> Requirement:
    """A label as the extractor would ideally have produced it."""
    group = [
        r.id
        for r in tender.active
        if label.conflict_group and r.conflict_group == label.conflict_group and r.id != label.id
    ]
    return Requirement(
        id=label.id,
        category=CATEGORY[label.kind],
        text=label.text,
        mandatory=label.mandatory,
        from_corrigendum=label.document == "corrigendum",
        source_document_id=None,
        source_page=label.page,
        source_quote=label.quote,
        citation_verified=True,
        min_turnover_inr=label.min_turnover_inr,
        turnover_years=label.turnover_years,
        min_net_worth_inr=label.min_net_worth_inr,
        min_similar_projects=label.min_similar_projects,
        min_project_value_inr=label.min_project_value_inr,
        experience_years=label.experience_years,
        government_clients_only=label.government_clients_only,
        doc_type=label.doc_type,
        superseded_by="corrigendum" if label.superseded else None,
        conflicts_with=group,
    )


def _profile(c: EvalCompany) -> CompanyProfile:
    """The profile get_profile would return for this company (what check_financial reads)."""
    years = sorted(c.turnover.items(), reverse=True)  # newest first
    latest = [Decimal(v) for _, v in years[:3]]
    return CompanyProfile(
        company_id=uuid.uuid4(),
        name=c.name,
        gstin=c.gstin,
        pan=None,
        udyam_no=None,
        msme_category=c.msme_category,
        state=c.state,
        operating_states=[c.state],
        sectors=c.sectors,
        keywords=[],
        annual_turnover=[
            FinancialYearTurnover(financial_year=fy, turnover=Decimal(v)) for fy, v in years
        ],
        average_turnover_last_3_fy=sum(latest, Decimal(0)) / len(latest),
        turnover_years_used=[fy for fy, _ in years[:3]],
        turnover_note=None,
        net_worth=Decimal(c.net_worth_inr),
        document_count=len(c.documents),
        past_project_count=len(c.projects),
        open_flag_count=0,
    )


def _documents(c: EvalCompany, today: date, on: date) -> list[CompanyDocumentInfo]:
    out = []
    for d in c.documents:
        until = today + timedelta(days=d.valid_days) if d.valid_days is not None else None
        out.append(
            CompanyDocumentInfo(
                document_id=uuid.uuid4(),
                doc_type=d.doc_type,
                title=d.title,
                issued_on=None,
                valid_until=until,
                status="no_expiry" if until is None else ("valid" if until >= on else "expired"),
                days_until_expiry=None if until is None else (until - on).days,
            )
        )
    return out


def _experience(
    req: Requirement, label: ExpectedRequirement, c: EvalCompany, today: date, on: date
) -> CheckResult:
    """The same filters get_past_projects applies, then the labelled similarity."""
    candidates: list[PastProjectInfo] = []
    judgements: dict[str, ProjectJudgement] = {}
    for p in c.projects:
        end = today - timedelta(days=p.ended_days_ago)
        government = p.client_type is not ClientType.PRIVATE
        if label.government_clients_only and not government:
            continue
        if label.min_project_value_inr is not None and p.value_inr < label.min_project_value_inr:
            continue
        if label.experience_years and end < on - timedelta(days=365 * label.experience_years):
            continue
        info = PastProjectInfo(
            project_id=uuid.uuid4(),
            title=p.title,
            client_name=p.client_name,
            client_type=p.client_type,
            is_government=government,
            value=Decimal(p.value_inr),
            start_date=None,
            end_date=end,
            description=None,
            has_completion_certificate=p.certificate,
        )
        candidates.append(info)
        similar = "yes" if set(p.kinds) & set(label.work_kinds) else "no"
        judgements[str(info.project_id)] = ProjectJudgement(
            project_ref=str(info.project_id), similar=similar, reason="labelled"
        )
    return decide_experience(req, candidates, judgements)


def expected_results(tender: TenderLabel, c: EvalCompany, today: date) -> list[CheckResult]:
    """What each active requirement's check should come out as, for this company."""
    on = today + timedelta(days=tender.deadline_days)  # eligibility is judged at the deadline
    results = []
    docs = _documents(c, today, on)
    holds_udyam = any(d.doc_type == "udyam" and d.status != "expired" for d in docs)
    for label in tender.active:
        req = as_requirement(label, tender)
        if c.msme_category in label.waived_for and holds_udyam:
            checker = CHECKER.get(label.kind, "manual")
            reason = "Waived for Micro and Small Enterprises with a Udyam certificate."
            results.append(CheckResult.for_requirement(req, checker, CheckStatus.MET, reason))
        elif label.kind in ("turnover", "net_worth"):
            results.append(check_financial(req, _profile(c)))
        elif label.kind == "certificate":
            results.append(check_certificate(req, docs))
        elif label.kind == "experience":
            results.append(_experience(req, label, c, today, on))
        else:  # technical / other: no automatic check; a person confirms
            results.append(
                CheckResult.for_requirement(req, "manual", CheckStatus.UNCLEAR, "Manual check.")
            )
    return results


# Best first: which of a set of alternatives the company should be judged on.
_BEST = [CheckStatus.MET, CheckStatus.MISSING_DOC, CheckStatus.UNCLEAR, CheckStatus.NOT_MET]


def expected_assessment(tender: TenderLabel, c: EvalCompany, today: date) -> Assessment:
    requirements = [as_requirement(r, tender) for r in tender.requirements]
    results = expected_results(tender, c, today)
    # Alternatives ("3 orders of 40% OR 2 of 50%"): the company needs only the
    # one it meets best; the others are set aside like superseded criteria.
    status = {r.requirement_id: r.status for r in results}
    groups: dict[str, list[str]] = {}
    for label in tender.active:
        if label.alternative_group:
            groups.setdefault(label.alternative_group, []).append(label.id)
    dropped: dict[str, str] = {}
    for ids in groups.values():
        best = min(ids, key=lambda i: _BEST.index(status[i]))
        dropped |= {i: best for i in ids if i != best}
    requirements = [
        r.model_copy(update={"superseded_by": dropped[r.id]}) if r.id in dropped else r
        for r in requirements
    ]
    results = [r for r in results if r.requirement_id not in dropped]
    risks = (
        [
            Risk(
                id="K1",
                severity=Severity.HIGH,
                clause="labelled high risk",
                explanation="labelled",
                source_document_id=None,
                source_page=1,
                source_quote="",
                citation_verified=True,
            )
        ]
        if tender.high_risk
        else []
    )
    return assess(requirements, results, risks, [], [])


def expected_verdict(tender: TenderLabel, c: EvalCompany, today: date) -> Recommendation:
    return expected_assessment(tender, c, today).recommendation
