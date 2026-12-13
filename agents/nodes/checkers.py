"""financial_checker, certificate_checker, experience_checker.

Design rule: compare numbers and dates in code; use the LLM only for
judgement. "Is ₹53 lakh at least ₹40 lakh?" and "is this ISO certificate
valid on the bid deadline?" have exact answers, and code gets them right
every time for free. Only "is a UPS installation similar to supplying
desktops?" goes to the LLM (experience_similarity prompt).

Each node: pick its requirements, fetch company data via company-mcp,
decide with a pure function (unit-tested on its own), flag missing
documents, return {"results": [...]}. The `results` reducer appends, so the
branches don't overwrite each other.
"""

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from langgraph.runtime import Runtime

from agents.context import BidContext, dumps_compact
from agents.criteria import resolve_alternatives, waiver_result
from agents.nodes.common import (
    failed_check,
    flag_missing_documents,
    inr,
    reference_date,
    requirements_of,
)
from agents.prompts import EXPERIENCE_SIMILARITY
from agents.prompts.experience_similarity_v1 import ProjectJudgement
from agents.state import (
    BidState,
    Checker,
    CheckResult,
    CheckStatus,
    Evidence,
    Requirement,
    RequirementCategory,
)
from agents.tools import ToolCallError
from core.llm import LLMError, Usage
from db.models.enums import CompanyDocType
from mcp_servers.company_mcp.schemas import CompanyDocumentInfo, CompanyProfile, PastProjectInfo

# Worst wins when one requirement has several sub-checks (turnover + net worth).
_SEVERITY = {
    CheckStatus.MET: 0,
    CheckStatus.UNCLEAR: 1,
    CheckStatus.MISSING_DOC: 2,
    CheckStatus.NOT_MET: 3,
}


async def _flag(
    ctx: BidContext, state: BidState, results: list[CheckResult], reqs: list[Requirement], node: str
) -> list[str]:
    """Flag missing documents; a failure here is reported, not fatal: the
    check results themselves are still right."""
    # An option of an either/or criterion that another option beats needs no
    # documents (agents/criteria.py); the aggregator sets it aside for good.
    needed = {r.id for r in resolve_alternatives(reqs, results) if r.active}
    results = [r for r in results if r.requirement_id in needed]
    try:
        await flag_missing_documents(ctx, state, results, reqs, node)
    except ToolCallError as exc:
        return [f"{node}: could not flag missing documents: {exc}"]
    return []


async def _waived(
    ctx: BidContext, state: BidState, reqs: list[Requirement], checker: Checker, node: str
) -> tuple[list[CheckResult], list[Requirement]]:
    """Split off the requirements this company is exempt from (MSE waiver):
    they are met without checking. Costs two tool calls, only when the tender
    has a waiver at all."""
    if not any(r.waived_for for r in reqs):
        return [], reqs
    profile = await ctx.tools.get_profile(state["company_id"], node=node)
    docs = await ctx.tools.list_documents(
        state["company_id"], valid_on=reference_date(state.get("tender")), node=node
    )
    waived: list[CheckResult] = []
    rest: list[Requirement] = []
    for r in reqs:
        if (res := waiver_result(r, profile, docs.documents, checker)) is not None:
            waived.append(res)
        else:
            rest.append(r)
    return waived, rest


# --- financial ------------------------------------------------------------------


def check_financial(req: Requirement, profile: CompanyProfile) -> CheckResult:
    parts: list[tuple[CheckStatus, str]] = []
    evidence: list[Evidence] = []
    missing: CompanyDocType | None = None

    if req.min_turnover_inr is not None:
        years = req.turnover_years or 3
        on_record = profile.annual_turnover[:years]  # newest first
        if not on_record:
            parts.append((CheckStatus.MISSING_DOC, "No turnover figures on record."))
            missing = CompanyDocType.AUDITED_FINANCIALS
        else:
            avg = sum((y.turnover for y in on_record), Decimal(0)) / len(on_record)
            evidence.append(
                Evidence(
                    source="company",
                    description=f"Average turnover over {len(on_record)} FY: {inr(avg)} ("
                    + ", ".join(f"{y.financial_year}: {inr(y.turnover)}" for y in on_record)
                    + ")",
                )
            )
            need = f"required {inr(req.min_turnover_inr)}"
            if len(on_record) < years:
                parts.append(
                    (
                        CheckStatus.UNCLEAR,
                        f"Only {len(on_record)} of {years} years on record "
                        f"(average {inr(avg)}, {need}).",
                    )
                )
            elif avg >= req.min_turnover_inr:
                parts.append((CheckStatus.MET, f"Average turnover {inr(avg)} meets the {need}."))
            else:
                parts.append(
                    (CheckStatus.NOT_MET, f"Average turnover {inr(avg)} is below the {need}.")
                )

    if req.min_net_worth_inr is not None:
        if profile.net_worth is None:
            parts.append((CheckStatus.MISSING_DOC, "No net worth on record."))
            missing = CompanyDocType.AUDITED_FINANCIALS
        else:
            evidence.append(
                Evidence(source="company", description=f"Net worth {inr(profile.net_worth)}")
            )
            ok = profile.net_worth >= req.min_net_worth_inr
            parts.append(
                (
                    CheckStatus.MET if ok else CheckStatus.NOT_MET,
                    f"Net worth {inr(profile.net_worth)} "
                    f"{'meets' if ok else 'is below'} the required {inr(req.min_net_worth_inr)}.",
                )
            )

    if not parts:
        parts.append((CheckStatus.UNCLEAR, "No numeric threshold could be read; check manually."))

    status = max((s for s, _ in parts), key=_SEVERITY.__getitem__)
    return CheckResult.for_requirement(
        req,
        "financial",
        status,
        " ".join(reason for _, reason in parts),
        evidence=evidence,
        missing_doc_type=missing if status is CheckStatus.MISSING_DOC else None,
    )


async def financial_checker(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    node = "financial_checker"
    reqs = requirements_of(state, RequirementCategory.FINANCIAL)
    if not reqs:
        return {"results": []}
    ctx = runtime.context
    try:
        waived, to_check = await _waived(ctx, state, reqs, "financial", node)
        profile = await ctx.tools.get_profile(state["company_id"], node=node)
    except ToolCallError as exc:
        return {"results": failed_check(reqs, "financial", exc), "errors": [f"{node}: {exc}"]}
    results = waived + [check_financial(r, profile) for r in to_check]
    return {"results": results, "errors": await _flag(ctx, state, results, reqs, node)}


# --- certificates -----------------------------------------------------------------


# "ISO 9001:2015", "ISO/IEC 27001:2022", "ISO-14001". One document type
# ("iso") covers every standard, so the number decides: an ISO 9001
# certificate does not meet a requirement for ISO 27001 (hard eval suite, T40).
ISO_STANDARD = re.compile(r"\bISO\s*(?:/\s*IEC\s*)?[-:]?\s*(\d{4,5})\b", re.IGNORECASE)


def iso_standards(text: str) -> set[str]:
    return set(ISO_STANDARD.findall(text))


def _iso_gap(
    req: Requirement, wanted: set[str], usable: list[CompanyDocumentInfo]
) -> CheckResult | None:
    """A result if the company's valid ISO certificates don't cover every
    standard the requirement names; None if they do."""
    held = set().union(*(iso_standards(d.title) for d in usable))
    missing = sorted(wanted - held)
    if not missing:
        return None
    asked = ", ".join(f"ISO {n}" for n in sorted(wanted))
    if any(not iso_standards(d.title) for d in usable):
        # A certificate that doesn't say which standard: a person must look.
        return CheckResult.for_requirement(
            req,
            "certificate",
            CheckStatus.UNCLEAR,
            f"The tender asks for {asked}; an ISO certificate on file doesn't name its "
            "standard. Check which one it is.",
        )
    on_file = ", ".join(f"ISO {n}" for n in sorted(held)) or "none"
    return CheckResult.for_requirement(
        req,
        "certificate",
        CheckStatus.MISSING_DOC,
        f"The tender asks for {asked}; on file: {on_file}. "
        f"Missing: {', '.join(f'ISO {n}' for n in missing)}.",
        missing_doc_type=CompanyDocType.ISO,
    )


def check_certificate(req: Requirement, documents: list[CompanyDocumentInfo]) -> CheckResult:
    if req.doc_type is None or req.doc_type is CompanyDocType.OTHER:
        return CheckResult.for_requirement(
            req,
            "certificate",
            CheckStatus.UNCLEAR,
            "Not a document type we track; check manually.",
        )
    matches = [d for d in documents if d.doc_type == req.doc_type]
    usable = [d for d in matches if d.status in ("valid", "no_expiry")]
    if req.doc_type is CompanyDocType.ISO and usable:
        wanted = iso_standards(f"{req.text} {req.source_quote}")
        if wanted and (gap := _iso_gap(req, wanted, usable)) is not None:
            return gap
        if wanted:
            usable = [d for d in usable if iso_standards(d.title) & wanted]
    if usable:
        return CheckResult.for_requirement(
            req,
            "certificate",
            CheckStatus.MET,
            f"{usable[0].title} on file"
            + (f", valid until {usable[0].valid_until}." if usable[0].valid_until else "."),
            evidence=[
                Evidence(
                    source="company",
                    description=f"{d.title} ({d.status}"
                    + (f", until {d.valid_until})" if d.valid_until else ")"),
                    ref=str(d.document_id),
                )
                for d in usable
            ],
        )
    if matches:
        latest = max(matches, key=lambda d: d.valid_until or date.min)
        reason = f"{latest.title} expired on {latest.valid_until}, before the bid deadline."
        evidence = [Evidence(source="company", description=reason, ref=str(latest.document_id))]
    else:
        reason = f"No {req.doc_type.value} document on file."
        evidence = []
    return CheckResult.for_requirement(
        req,
        "certificate",
        CheckStatus.MISSING_DOC,
        reason,
        evidence=evidence,
        missing_doc_type=req.doc_type,
    )


async def certificate_checker(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    node = "certificate_checker"
    reqs = requirements_of(state, RequirementCategory.CERTIFICATE)
    if not reqs:
        return {"results": []}
    ctx = runtime.context
    try:
        waived, to_check = await _waived(ctx, state, reqs, "certificate", node)
        docs = await ctx.tools.list_documents(
            state["company_id"], valid_on=reference_date(state.get("tender")), node=node
        )
    except ToolCallError as exc:
        return {"results": failed_check(reqs, "certificate", exc), "errors": [f"{node}: {exc}"]}
    results = waived + [check_certificate(r, docs.documents) for r in to_check]
    return {"results": results, "errors": await _flag(ctx, state, results, reqs, node)}


# --- experience -----------------------------------------------------------------


def decide_experience(
    req: Requirement,
    candidates: list[PastProjectInfo],
    judgements: dict[str, ProjectJudgement],
) -> CheckResult:
    """`candidates` already pass value/date/client filters; `judgements` maps
    project_id -> the LLM's similarity verdict."""
    needed = req.min_similar_projects or 1
    if not candidates:
        return CheckResult.for_requirement(
            req,
            "experience",
            CheckStatus.NOT_MET,
            f"No past project passes the value/date/client conditions (need {needed}).",
        )

    def verdict(p: PastProjectInfo) -> str:
        j = judgements.get(str(p.project_id))
        return j.similar if j else "unclear"

    similar = [p for p in candidates if verdict(p) == "yes"]
    unclear = [p for p in candidates if verdict(p) == "unclear"]
    certified = [p for p in similar if p.has_completion_certificate]
    evidence = [
        Evidence(
            source="company",
            description=f"{p.title} for {p.client_name}, {inr(p.value)}, completed {p.end_date}: "
            f"similar={verdict(p)}"
            + (
                f" ({judgements[str(p.project_id)].reason})"
                if str(p.project_id) in judgements
                else ""
            )
            + ("" if p.has_completion_certificate else "; no completion certificate"),
            ref=str(p.project_id),
        )
        for p in [*similar, *unclear]
    ]

    def result(status: CheckStatus, reason: str, **kw: object) -> CheckResult:
        return CheckResult.for_requirement(
            req, "experience", status, reason, evidence=evidence, **kw
        )

    if len(certified) >= needed:
        return result(
            CheckStatus.MET,
            f"{len(certified)} similar project(s) with completion certificates (need {needed}).",
        )
    if len(similar) >= needed:
        return result(
            CheckStatus.MISSING_DOC,
            f"{len(similar)} similar project(s) qualify, but only {len(certified)} have "
            f"completion certificates (need {needed}).",
            missing_doc_type=CompanyDocType.EXPERIENCE_CERT,
        )
    if len(similar) + len(unclear) >= needed:
        return result(
            CheckStatus.UNCLEAR,
            f"{len(similar)} clearly similar, {len(unclear)} unclear (need {needed}); "
            "check manually.",
        )
    return result(
        CheckStatus.NOT_MET,
        f"Only {len(similar)} similar project(s) meet the conditions (need {needed}).",
    )


async def _judge_similarity(
    ctx: BidContext, req: Requirement, candidates: list[PastProjectInfo], node: str
) -> tuple[dict[str, ProjectJudgement], Usage]:
    # Short refs (P1, P2) in the prompt; the model never handles UUIDs.
    by_ref = {f"P{i}": p for i, p in enumerate(candidates, start=1)}
    projects = "\n".join(
        f"{ref}: "
        + dumps_compact(
            {"title": p.title, "client": p.client_name, "description": p.description or ""}
        )
        for ref, p in by_ref.items()
    )
    result = await ctx.ask(
        node,
        EXPERIENCE_SIMILARITY.spec,
        {
            "requirement": req.text,
            "similar_work": req.similar_work or "as described in the criterion",
            "projects": projects,
        },
        EXPERIENCE_SIMILARITY.output,
    )
    judgements = {
        str(by_ref[j.project_ref.strip()].project_id): j
        for j in result.output.judgements
        if j.project_ref.strip() in by_ref
    }
    return judgements, result.usage


async def experience_checker(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    node = "experience_checker"
    reqs = requirements_of(state, RequirementCategory.EXPERIENCE)
    if not reqs:
        return {"results": []}
    ctx = runtime.context
    on = reference_date(state.get("tender"))
    try:
        results, to_check = await _waived(ctx, state, reqs, "experience", node)
    except ToolCallError as exc:
        return {"results": failed_check(reqs, "experience", exc), "errors": [f"{node}: {exc}"]}
    usage: list[Usage] = []
    errors: list[str] = []
    for req in to_check:
        try:
            past = await ctx.tools.get_past_projects(
                state["company_id"],
                government_only=req.government_clients_only,
                min_value=req.min_project_value_inr,
                completed_after=(
                    on - timedelta(days=365 * req.experience_years)
                    if req.experience_years
                    else None
                ),
                node=node,
            )
            judgements: dict[str, ProjectJudgement] = {}
            if past.projects:
                judgements, u = await _judge_similarity(ctx, req, past.projects, node)
                usage.append(u)
            results.append(decide_experience(req, past.projects, judgements))
        except (ToolCallError, LLMError) as exc:
            results += failed_check([req], "experience", exc)
            errors.append(f"{node} {req.id}: {exc}")
    errors += await _flag(ctx, state, results, reqs, node)
    return {"results": results, "llm_usage": usage, "errors": errors}
