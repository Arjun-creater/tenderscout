"""Score and recommendation: deterministic rules, no LLM.

Why rules and not "ask the model for a verdict": the recommendation must be
explainable line by line, identical for identical inputs, and testable. The
LLM's job ended at reading the tender; here we only count.

Score (0-100) = weighted share of requirements satisfied:
  weight: mandatory 2, optional 1
  value:  met 1, unclear 0.5, missing_doc 0.5 (fixable), not_met 0

Recommendation:
  no_bid        a mandatory requirement is not_met AND its citation verified
                (a not_met on an unverified quote might be a misread clause).
                If the tender contradicts itself on that criterion
                (agents/reconcile.py), only when EVERY version is not_met
  needs_review  any mandatory requirement unclear / missing_doc, any
                unverified citation, any high-severity risk, any node error,
                no requirements found at all, or a contradiction where the
                company meets one version and fails another (the buyer
                must say which applies: a pre-bid query)
  bid           otherwise
Requirements replaced by a corrigendum or duplicated (superseded_by set) are
left out entirely: not checked, not scored.
The score informs; it never decides. A person always makes the final call.
"""

from collections import Counter
from decimal import Decimal

from agents.reconcile import conflict_groups
from agents.state import (
    Assessment,
    CheckResult,
    CheckStatus,
    MissingDocument,
    Requirement,
    RequirementCategory,
    Risk,
    Severity,
    active_requirements,
)
from core.llm import Usage
from db.models.enums import Recommendation

WEIGHT = {True: 2.0, False: 1.0}
VALUE = {
    CheckStatus.MET: 1.0,
    CheckStatus.UNCLEAR: 0.5,
    CheckStatus.MISSING_DOC: 0.5,
    CheckStatus.NOT_MET: 0.0,
}
AUTO_CHECKED = {
    RequirementCategory.FINANCIAL,
    RequirementCategory.EXPERIENCE,
    RequirementCategory.CERTIFICATE,
}


def manual_results(
    requirements: list[Requirement], results: list[CheckResult]
) -> list[CheckResult]:
    """'unclear' results for requirements no checker covered (technical/other
    categories, or a branch that produced nothing), so every requirement has
    exactly one result and nothing silently counts as met."""
    covered = {r.requirement_id for r in results}
    out = []
    for req in active_requirements(requirements):
        if req.id in covered:
            continue
        reason = (
            "Not checked automatically; a person must confirm this."
            if req.category not in AUTO_CHECKED
            else "No result from the automatic check; check manually."
        )
        out.append(CheckResult.for_requirement(req, "manual", CheckStatus.UNCLEAR, reason))
    return out


def assess(
    requirements: list[Requirement],
    results: list[CheckResult],
    risks: list[Risk],
    usage: list[Usage],
    errors: list[str],
) -> Assessment:
    superseded = [r.id for r in requirements if not r.active]
    conflicts = conflict_groups(requirements)
    requirements = active_requirements(requirements)
    by_req = {r.requirement_id: r for r in results}
    reqs = {r.id: r for r in requirements}
    # A requirement in a contradiction where the company fails some versions
    # but not all: its not_met is a question for the buyer, not a blocker.
    disputed: set[str] = set()
    for group in conflicts:
        failed = [
            i
            for i in group
            if (res := by_req.get(i)) is not None
            and res.status is CheckStatus.NOT_MET
            and reqs[i].citation_verified
        ]
        if failed and len(failed) < len(group):
            disputed.update(failed)

    total_w = sum(WEIGHT[r.mandatory] for r in requirements)
    got_w = sum(
        WEIGHT[r.mandatory] * VALUE[by_req[r.id].status] for r in requirements if r.id in by_req
    )
    score = round(100 * got_w / total_w, 1) if total_w else 0.0

    blocking: list[str] = []  # -> no_bid
    review: list[str] = []  # -> needs_review
    for req in requirements:
        res = by_req.get(req.id)
        if res is None or not req.mandatory:
            continue
        label = f"{req.id} ({req.text})"
        if res.status is CheckStatus.NOT_MET:
            if req.id in disputed:
                continue  # one review reason per contradiction, below
            if req.citation_verified:
                blocking.append(f"Not met: {label}. {res.reason}")
            else:
                review.append(f"Not met, but its tender quote could not be verified: {label}")
        elif res.status is CheckStatus.MISSING_DOC:
            review.append(f"Document missing: {label}. {res.reason}")
        elif res.status is CheckStatus.UNCLEAR:
            review.append(f"Needs a person: {label}. {res.reason}")

    for group in conflicts:
        if disputed.intersection(group):
            review.append(contradiction_reason(group, reqs, by_req))

    unverified = [r.id for r in requirements if r.citation_verified is False]
    unverified += [k.id for k in risks if k.citation_verified is False]
    if unverified:
        review.append(f"Quotes not found on the cited page: {', '.join(unverified)}.")
    high = [k.id for k in risks if k.severity is Severity.HIGH and k.citation_verified]
    for k in risks:
        if k.id in high:
            review.append(f"High risk: {k.clause} (page {k.source_page}). {k.explanation}")
    review += [f"Analysis problem: {e}" for e in errors]
    if not requirements:
        review.append("No eligibility requirements were found; read the tender manually.")

    if blocking:
        rec = Recommendation.NO_BID
    elif review:
        rec = Recommendation.NEEDS_REVIEW
    else:
        rec = Recommendation.BID

    counts = Counter(r.status.value for r in by_req.values() if r.requirement_id in reqs)
    missing = [
        MissingDocument(
            doc_type=r.missing_doc_type, requirement_id=r.requirement_id, reason=r.reason
        )
        for r in results
        if r.status is CheckStatus.MISSING_DOC
        and r.missing_doc_type is not None
        and r.requirement_id in reqs  # not for a set-aside alternative or replaced criterion
    ]
    cost = sum((u.cost_usd or Decimal(0) for u in usage), Decimal(0))
    reasons = blocking + review
    summary = (
        f"Recommendation: {rec.value} (score {score:.0f}/100). "
        f"{counts.get('met', 0)} of {len(requirements)} requirements met"
        + (f"; {len(missing)} document(s) missing" if missing else "")
        + (f"; {len(high)} high risk(s)" if high else "")
        + "."
    )
    return Assessment(
        score=score,
        recommendation=rec,
        reasons=reasons,
        status_counts=dict(counts),
        missing_documents=missing,
        unverified_citations=unverified,
        high_risks=high,
        llm_cost_usd=float(cost),
        summary=summary,
        conflicts=conflicts,
        superseded=superseded,
    )


def contradiction_reason(
    group: list[str], reqs: dict[str, Requirement], by_req: dict[str, CheckResult]
) -> str:
    parts = []
    for i in group:
        r = reqs[i]
        res = by_req.get(i)
        parts.append(f"{i} (p. {r.source_page}): {r.text} [{res.status if res else 'unchecked'}]")
    return (
        "The tender states this requirement differently, and the company fails "
        "only some versions: " + "; ".join(parts) + ". Ask the buyer which applies (pre-bid query)."
    )
