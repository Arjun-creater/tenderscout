"""The bid path: compliance_checklist (pure code) and draft_documents (LLM).

Both run in parallel after a person decides to bid.

compliance_checklist uses no LLM: everything it needs (requirement statuses,
missing documents, EMD, deadline, risky clauses) is already in state as
structured data, so code builds it: instant, free and testable.

draft_documents writes the cover letter, compliance statement and
declarations with the LLM, then checks the result in code: every GSTIN, PAN,
Udyam number and rupee amount must appear in the company profile or the
tender text the model was given. Mismatches are listed on the draft as
`unsupported_facts` for the person to check, never silently kept. Claims of
compliance are checked too (`compliance_issues`): a blanket "we meet all the
criteria" while a requirement is not met, or a table row marked "Complies"
whose check result says otherwise.
"""

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from langgraph.runtime import Runtime

from agents.context import BidContext, dumps_compact
from agents.nodes.common import inr
from agents.nodes.passages import retrieve_passages
from agents.prompts import DRAFT_DOCUMENTS
from agents.reconcile import conflict_groups
from agents.state import (
    BidState,
    ChecklistItem,
    ChecklistStatus,
    CheckResult,
    CheckStatus,
    DraftDocument,
    Requirement,
    Risk,
    Severity,
    active_requirements,
)
from agents.tools import ToolCallError
from core.llm import LLMError
from mcp_servers.company_mcp.schemas import CompanyProfile
from mcp_servers.tender_mcp.schemas import TenderDetail

IST = ZoneInfo("Asia/Kolkata")
STATUS_ORDER = [
    ChecklistStatus.BLOCKER,
    ChecklistStatus.ACTION_NEEDED,
    ChecklistStatus.CHECK_MANUALLY,
    ChecklistStatus.READY,
]

# --- compliance_checklist ------------------------------------------------------------


def _requirement_item(req: Requirement, res: CheckResult | None) -> ChecklistItem:
    def item(status: ChecklistStatus, action: str | None, **kw: Any) -> ChecklistItem:
        return ChecklistItem(
            id="",
            kind="requirement",
            item=req.text,
            status=status,
            action=action,
            requirement_id=req.id,
            source_page=req.source_page,
            **kw,
        )

    if res is None:
        return item(ChecklistStatus.CHECK_MANUALLY, "Not checked automatically.")
    match res.status:
        case CheckStatus.MET:
            proof = "; ".join(e.description for e in res.evidence if e.source == "company")
            return item(ChecklistStatus.READY, f"Attach proof: {proof}" if proof else None)
        case CheckStatus.MISSING_DOC:
            return item(ChecklistStatus.ACTION_NEEDED, res.reason, doc_type=res.missing_doc_type)
        case CheckStatus.NOT_MET:
            blocked = ChecklistStatus.BLOCKER if req.mandatory else ChecklistStatus.ACTION_NEEDED
            return item(blocked, res.reason)
        case _:
            return item(ChecklistStatus.CHECK_MANUALLY, res.reason)


def _conflict_item(group: list[Requirement], by_req: dict[str, CheckResult]) -> ChecklistItem:
    versions = "; ".join(
        f"p. {r.source_page}: {r.text} ({by_req[r.id].status if r.id in by_req else 'unchecked'})"
        for r in group
    )
    return ChecklistItem(
        id="",
        kind="requirement",
        item=f"The tender states this requirement differently: {versions}",
        status=ChecklistStatus.CHECK_MANUALLY,
        action="Ask the buyer which version applies (pre-bid query) before bidding.",
        requirement_id=group[0].id,
        source_page=group[0].source_page,
    )


def _submission_items(tender: TenderDetail, now: datetime) -> list[ChecklistItem]:
    items = []
    if tender.bid_deadline:
        deadline = tender.bid_deadline.astimezone(IST).strftime("%d %b %Y, %H:%M IST")
        passed = tender.bid_deadline <= now
        items.append(
            ChecklistItem(
                id="",
                kind="submission",
                item=f"Submit the bid before {deadline}",
                status=ChecklistStatus.BLOCKER if passed else ChecklistStatus.ACTION_NEEDED,
                action="The deadline has passed." if passed else None,
            )
        )
    if tender.emd_amount:
        items.append(
            ChecklistItem(
                id="",
                kind="submission",
                item=f"Earnest money deposit (EMD) of {inr(tender.emd_amount)}",
                status=ChecklistStatus.ACTION_NEEDED,
                action="Arrange the EMD, or attach the Udyam certificate if the tender "
                "exempts micro and small enterprises (check the EMD clause).",
            )
        )
    items.append(
        ChecklistItem(
            id="",
            kind="submission",
            item="Complete, sign and upload the drafted cover letter and declarations",
            status=ChecklistStatus.ACTION_NEEDED,
            action="Fill every [FILL: ...] gap, check any unsupported facts, and fix "
            "every compliance issue flagged on a draft.",
        )
    )
    return items


def _risk_items(risks: Iterable[Risk]) -> list[ChecklistItem]:
    return [
        ChecklistItem(
            id="",
            kind="risk",
            item=f"{r.clause} ({r.severity} risk)",
            status=ChecklistStatus.CHECK_MANUALLY,
            action=f"Accept or seek clarification before bidding: {r.explanation}",
            source_page=r.source_page,
        )
        for r in risks
        if r.severity in (Severity.HIGH, Severity.MEDIUM) and r.citation_verified
    ]


def build_checklist(
    tender: TenderDetail,
    requirements: list[Requirement],
    results: list[CheckResult],
    risks: list[Risk],
    *,
    now: datetime | None = None,
) -> list[ChecklistItem]:
    by_req = {r.requirement_id: r for r in results}
    active = active_requirements(requirements)  # replaced ones don't need doing
    reqs = {r.id: r for r in active}
    grouped: set[str] = set()
    items = []
    for group in conflict_groups(requirements):
        statuses = {by_req[i].status if i in by_req else None for i in group}
        if len(statuses) > 1:  # the versions disagree: one item for the person
            items.append(_conflict_item([reqs[i] for i in group], by_req))
            grouped.update(group)
    items += [_requirement_item(r, by_req.get(r.id)) for r in active if r.id not in grouped]
    items += _submission_items(tender, now or datetime.now(UTC))
    items += _risk_items(risks)
    # Blockers first, then things to do, then manual checks, then ready.
    # sort() is stable, so requirement order is kept within each group.
    items.sort(key=lambda i: STATUS_ORDER.index(i.status))
    return [i.model_copy(update={"id": f"L{n}"}) for n, i in enumerate(items, start=1)]


async def compliance_checklist(state: BidState) -> dict[str, Any]:
    return {
        "checklist": build_checklist(
            state["tender"],
            state.get("requirements", []),
            state.get("results", []),
            state.get("risks", []),
        )
    }


# --- draft_documents -----------------------------------------------------------------

NODE = "draft_documents"
DRAFT_QUERIES = [
    "format of covering letter or bid submission letter",
    "declaration or undertaking to be submitted by the bidder",
    "self declaration that the bidder is not blacklisted or debarred",
    "MSE purchase preference, Udyam certificate and EMD exemption",
]
DRAFT_BUDGET_TOKENS = 6000

PLACEHOLDER = re.compile(r"\[FILL:[^\]]*\]")
GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b")
PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
UDYAM = re.compile(r"\bUDYAM-[A-Z]{2}-\d{2}-\d{7}\b")
AMOUNT = re.compile(
    r"(?:₹|\bRs\.?|\bINR)\s*([\d,]+(?:\.\d+)?)\s*(crores?|lakhs?|lacs?)?", re.IGNORECASE
)
UNIT = {"crore": Decimal(10_000_000), "lakh": Decimal(100_000), "lac": Decimal(100_000)}


def amounts_in(text: str) -> list[tuple[str, Decimal]]:
    """Rupee amounts as (as written, value in INR): '₹53.0 lakh' -> 5300000."""
    found = []
    for m in AMOUNT.finditer(text):
        try:
            value = Decimal(m.group(1).replace(",", ""))
        except InvalidOperation:
            continue
        if unit := m.group(2):
            value *= UNIT[unit.lower().rstrip("s")]
        found.append((m.group(0).strip(), value))
    return found


def identifiers_in(text: str) -> list[str]:
    ids = GSTIN.findall(text) + UDYAM.findall(text)
    # A PAN is also characters 3-12 of a GSTIN; \b keeps those from matching.
    return ids + PAN.findall(text)


def unsupported_facts(
    body: str, known_ids: set[str], known_amounts: Iterable[Decimal]
) -> list[str]:
    """Identifiers and amounts in a draft that no source we gave the model contains."""
    amounts = list(known_amounts)
    bad = [i for i in identifiers_in(body) if i not in known_ids]
    for written, value in amounts_in(body):
        # 1% tolerance: '₹53.0 lakh' is a rounded ₹52,96,000.
        if not any(abs(value - k) <= max(Decimal(1), k / 100) for k in amounts):
            bad.append(written)
    return list(dict.fromkeys(bad))  # dedupe, keep order


# "we meet all the eligibility criteria", "fulfils the qualifying requirements",
# "comply with the eligible criteria": a general claim, as opposed to one
# about a named requirement.
BLANKET_CLAIM = re.compile(
    r"\b(?:meets?|meeting|satisf(?:y|ies|ying)|fulfil+s?|fulfil+ing|compl(?:y|ies|ying)\s+with)"
    r"\b[^.\n|]{0,40}?\b(?:eligib\w*|qualif\w*|pre-qualification)\b[^.\n|]{0,20}?"
    r"\b(?:criteria|criterion|requirements?|conditions?)\b",
    re.IGNORECASE,
)
NEGATION = re.compile(r"\b(?:not|never|unable|cannot)\b|n't\b", re.IGNORECASE)
ROW_ID = re.compile(r"^\s*\|\s*(R\d+)\s*\|", re.MULTILINE)
COMPLIES = re.compile(r"\bcompl(?:y|ies|iant)\b", re.IGNORECASE)


def compliance_issues(
    body: str, requirements: list[Requirement], results: list[CheckResult]
) -> list[str]:
    """Compliance claims in a draft that the check results don't support.

    Two checks, both on text the model wrote:
    - a general "we meet the eligibility criteria" while any active requirement
      is not met (negated sentences, "does not meet ...", are fine);
    - a table row "| R3 | ... Complies ... |" whose check result isn't met
      (v2 drafts start every row with the requirement id, so rows can be checked).
    """
    by_req = {r.requirement_id: r for r in results}
    active = active_requirements(requirements)
    open_ids = [
        r.id for r in active if (res := by_req.get(r.id)) is None or res.status != CheckStatus.MET
    ]
    issues: list[str] = []
    if open_ids:
        for m in BLANKET_CLAIM.finditer(body):
            line_start = body.rfind("\n", 0, m.start()) + 1
            before = body[max(line_start, m.start() - 30) : m.start()]
            if NEGATION.search(before) or NEGATION.search(m.group(0)):
                continue
            issues.append(
                f'General compliance claim "{m.group(0).strip()}" while '
                f"{', '.join(open_ids)} {'is' if len(open_ids) == 1 else 'are'} not met."
            )
    status = {r.id: (by_req[r.id].status if r.id in by_req else None) for r in active}
    for m in ROW_ID.finditer(body):
        rid = m.group(1)
        line_end = body.find("\n", m.end())
        row = body[m.start() : line_end if line_end != -1 else len(body)]
        if rid not in status or not COMPLIES.search(row) or NEGATION.search(row):
            continue
        if status[rid] is not CheckStatus.MET:
            got = status[rid] or "unchecked"
            issues.append(f"{rid} is marked as complying, but its check result is {got}.")
    return list(dict.fromkeys(issues))


def _not_met_view(reqs: list[Requirement], results: list[CheckResult]) -> str:
    by_req = {r.requirement_id: r for r in results}
    lines = [
        f"{r.id} | {by_req[r.id].status if r.id in by_req else 'unchecked'} | {r.text}"
        for r in active_requirements(reqs)
        if r.id not in by_req or by_req[r.id].status is not CheckStatus.MET
    ]
    return "\n".join(lines) or "(none: every requirement is met)"


def _known_facts(
    profile: CompanyProfile, tender: TenderDetail, reqs: list[Requirement], tender_text: str
) -> tuple[set[str], list[Decimal]]:
    ids = {x for x in (profile.gstin, profile.pan, profile.udyam_no) if x}
    ids |= set(identifiers_in(tender_text))
    amounts = [t.turnover for t in profile.annual_turnover]
    amounts += [
        a
        for a in (
            profile.average_turnover_last_3_fy,
            profile.net_worth,
            tender.value_estimate,
            tender.emd_amount,
        )
        if a is not None
    ]
    for r in reqs:
        amounts += [
            Decimal(a)
            for a in (r.min_turnover_inr, r.min_net_worth_inr, r.min_project_value_inr)
            if a is not None
        ]
    amounts += [v for _, v in amounts_in(tender_text)]
    return ids, amounts


def _company_view(p: CompanyProfile) -> str:
    return dumps_compact(
        {
            "name": p.name,
            "gstin": p.gstin,
            "pan": p.pan,
            "udyam_no": p.udyam_no,
            "msme_category": p.msme_category,
            "state": p.state,
            "average_turnover_last_3_fy": inr(p.average_turnover_last_3_fy)
            if p.average_turnover_last_3_fy
            else None,
        }
    )


def _checks_view(reqs: list[Requirement], results: list[CheckResult]) -> str:
    by_req = {r.requirement_id: r for r in results}
    lines = []
    for req in active_requirements(reqs):  # replaced requirements would confuse
        res = by_req.get(req.id)
        lines.append(
            f"{req.id} | {res.status if res else 'unchecked'} | {req.text} | p.{req.source_page}"
        )
    return "\n".join(lines) or "(none)"


async def draft_documents(state: BidState, runtime: Runtime[BidContext]) -> dict[str, Any]:
    ctx = runtime.context
    tender = state["tender"]
    reqs = state.get("requirements", [])
    try:
        profile = await ctx.tools.get_profile(state["company_id"], node=NODE)
        passages = await retrieve_passages(
            ctx.tools,
            tender,
            node=NODE,
            queries=DRAFT_QUERIES,
            budget_tokens=min(DRAFT_BUDGET_TOKENS, ctx.extract_context_tokens),
            top_k=4,
            include_corrigenda=False,  # formats and declarations, not eligibility
        )
        result = await ctx.ask(
            NODE,
            DRAFT_DOCUMENTS.spec,
            {
                "title": tender.title,
                "source_ref": tender.source_ref,
                "organization": tender.organization or "[FILL: buying organisation]",
                "deadline": tender.bid_deadline.astimezone(IST).strftime("%d %b %Y, %H:%M IST")
                if tender.bid_deadline
                else "not published",
                "company": _company_view(profile),
                "checks": _checks_view(reqs, state.get("results", [])),
                "not_met": _not_met_view(reqs, state.get("results", [])),
                "passages": passages.render() or "(no format or declaration passages found)",
            },
            DRAFT_DOCUMENTS.output,
        )
    except (ToolCallError, LLMError) as exc:
        return {"drafts": [], "errors": [f"{NODE}: drafting failed: {exc}"]}

    tender_text = "\n".join(c.text for c in passages.refs.values())
    known_ids, known_amounts = _known_facts(profile, tender, reqs, tender_text)
    drafts = [
        DraftDocument(
            kind=d.kind,
            title=d.title,
            body=d.body,
            placeholders=list(dict.fromkeys(PLACEHOLDER.findall(d.body))),
            unsupported_facts=unsupported_facts(d.body, known_ids, known_amounts),
            compliance_issues=compliance_issues(d.body, reqs, state.get("results", [])),
        )
        for d in result.output.documents
    ]
    return {"drafts": drafts, "llm_usage": [result.usage]}
