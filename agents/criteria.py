"""Two procurement rules that change which criteria a company must meet.

Both come from how Indian tenders are written, and both were found by the
hard eval suite: before this, every criterion was checked as mandatory for
every company, so a company could be told "no bid" on a tender it qualified
for.

1. MSE exemptions. Public procurement policy lets Micro and Small
   Enterprises skip some criteria (usually prior turnover and experience) on
   showing a Udyam registration. Extraction records which enterprise
   categories a criterion is waived for (`waived_for`); `waiver_result` says
   whether this company gets the waiver: its category is listed AND it holds
   a Udyam certificate valid on the bid deadline. Being micro on paper is not
   enough: the buyer will ask for the certificate.

2. Alternatives. "Three similar works of 40% of the estimated cost, or two
   of 50%, or one of 80%" is ONE criterion with three ways to meet it.
   Extraction gives each option the same `alternative_group`;
   `resolve_alternatives` keeps the option the company meets best and sets
   the others aside, exactly like a criterion a corrigendum replaced
   (superseded_by), so scoring, the checklist and the UI need no new case.

Both are pure functions. The bid graph uses them, and so does the eval
oracle (evals/oracle.py), so the expected verdicts follow the same rules.
"""

from collections import defaultdict

from agents.state import Checker, CheckResult, CheckStatus, Evidence, Requirement
from db.models.enums import CompanyDocType, MsmeCategory
from mcp_servers.company_mcp.schemas import CompanyDocumentInfo, CompanyProfile

WAIVED = "Waived for {cat} enterprises with a valid Udyam registration (MSE exemption)."

# Best first: which option of a set of alternatives the company is judged on.
# missing_doc beats unclear: a document can be fetched, a doubt needs a person.
_BEST = [CheckStatus.MET, CheckStatus.MISSING_DOC, CheckStatus.UNCLEAR, CheckStatus.NOT_MET]


def waiver_result(
    req: Requirement,
    profile: CompanyProfile,
    documents: list[CompanyDocumentInfo],
    checker: Checker,
) -> CheckResult | None:
    """MET with the waiver as the reason, or None if no waiver applies.

    `documents` must be listed as of the bid deadline (their status is
    relative to it), like the certificate checker's.
    """
    if not req.waived_for or profile.msme_category not in req.waived_for:
        return None
    udyam = next(
        (
            d
            for d in documents
            if d.doc_type == CompanyDocType.UDYAM and d.status != "expired"  # Udyam has no expiry
        ),
        None,
    )
    if udyam is None:
        return None  # the criterion is checked as usual; certificate_checker asks for Udyam
    return CheckResult.for_requirement(
        req,
        checker,
        CheckStatus.MET,
        WAIVED.format(cat=MsmeCategory(profile.msme_category).value),
        evidence=[
            Evidence(
                source="company", description=f"Udyam: {udyam.title}", ref=str(udyam.document_id)
            ),
            Evidence(
                source="company",
                description=f"Enterprise category: {MsmeCategory(profile.msme_category).value}",
            ),
        ],
    )


def resolve_alternatives(
    requirements: list[Requirement], results: list[CheckResult]
) -> list[Requirement]:
    """Copies of `requirements` with every alternative but the best set aside.

    Best = best status (_BEST), then a verified quote, then extraction order.
    An option with no result yet counts as unclear. A group with one active
    member is left alone.
    """
    status = {r.requirement_id: r.status for r in results}
    groups: dict[str, list[Requirement]] = defaultdict(list)
    for r in requirements:
        if r.active and r.alternative_group:
            groups[r.alternative_group.strip().lower()].append(r)

    set_aside: dict[str, Requirement] = {}
    for members in groups.values():
        if len(members) < 2:
            continue

        def rank(r: Requirement) -> tuple[int, bool]:
            return (
                _BEST.index(status.get(r.id, CheckStatus.UNCLEAR)),
                r.citation_verified is not True,
            )

        best = min(members, key=rank)  # min is stable: ties keep extraction order
        set_aside |= {r.id: best for r in members if r is not best}

    if not set_aside:
        return requirements
    out = []
    for r in requirements:
        winner = set_aside.get(r.id)
        if winner is None:
            out.append(r)
            continue
        out.append(
            r.model_copy(
                update={
                    "superseded_by": winner.id,
                    "superseded_reason": (
                        f"Alternative to {winner.id}, which the company meets better "
                        f"({status.get(winner.id, CheckStatus.UNCLEAR)}); "
                        "only one option is needed."
                    ),
                }
            )
        )
    return out
