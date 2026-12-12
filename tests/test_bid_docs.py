"""compliance_checklist and the drafts' fact check: pure code, no DB, no LLM."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from agents.nodes.bid_docs import amounts_in, build_checklist, identifiers_in, unsupported_facts
from agents.state import (
    ChecklistStatus,
    CheckResult,
    CheckStatus,
    Evidence,
    Requirement,
    RequirementCategory,
    Risk,
    Severity,
)
from db.models.enums import CompanyDocType, TenderSource, TenderStatus
from mcp_servers.tender_mcp.schemas import TenderDetail

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
RANK = {"blocker": 0, "action_needed": 1, "check_manually": 2, "ready": 3}


def tender(**kw: object) -> TenderDetail:
    fields: dict[str, object] = {
        "tender_id": uuid.uuid4(),
        "source": TenderSource.MANUAL,
        "source_ref": "T-1",
        "title": "Desktops",
        "organization": "Buyer",
        "category": None,
        "location": None,
        "value_estimate": None,
        "emd_amount": Decimal("150000"),
        "bid_deadline": NOW + timedelta(days=10),
        "status": TenderStatus.OPEN,
        "document_count": 1,
        "published_at": None,
        "source_url": None,
        "days_to_deadline": 10,
        "corrigendum_count": 0,
        "documents": [],
    }
    fields.update(kw)
    return TenderDetail.model_validate(fields)


def req(rid: str, mandatory: bool = True) -> Requirement:
    return Requirement(
        id=rid,
        category=RequirementCategory.CERTIFICATE,
        text=f"Requirement {rid}",
        mandatory=mandatory,
        source_document_id=None,
        source_page=3,
        source_quote="quote",
    )


def result(r: Requirement, status: CheckStatus, **kw: object) -> CheckResult:
    return CheckResult.for_requirement(r, "certificate", status, f"{status} reason", **kw)


def test_checklist_puts_blockers_first_and_keeps_pages() -> None:
    r1, r2, r3, r4, r5 = req("R1"), req("R2"), req("R3"), req("R4"), req("R5", mandatory=False)
    results = [
        result(r1, CheckStatus.MET, evidence=[Evidence(source="company", description="GST cert")]),
        result(r2, CheckStatus.MISSING_DOC, missing_doc_type=CompanyDocType.ISO),
        result(r3, CheckStatus.NOT_MET),
        result(r4, CheckStatus.UNCLEAR),
        result(r5, CheckStatus.NOT_MET),
    ]
    items = build_checklist(tender(), [r1, r2, r3, r4, r5], results, [], now=NOW)

    by_req = {i.requirement_id: i for i in items if i.kind == "requirement"}
    assert by_req["R1"].status is ChecklistStatus.READY
    assert by_req["R1"].action == "Attach proof: GST cert"
    assert by_req["R2"].status is ChecklistStatus.ACTION_NEEDED
    assert by_req["R2"].doc_type is CompanyDocType.ISO
    assert by_req["R3"].status is ChecklistStatus.BLOCKER  # mandatory, not met
    assert by_req["R4"].status is ChecklistStatus.CHECK_MANUALLY
    assert by_req["R5"].status is ChecklistStatus.ACTION_NEEDED  # optional, not met
    assert all(i.source_page == 3 for i in by_req.values())

    order = [i.status for i in items]
    assert [s.value for s in order] == sorted((s.value for s in order), key=RANK.__getitem__)
    assert items[0].requirement_id == "R3" and items[-1].requirement_id == "R1"
    assert [i.id for i in items] == [f"L{n}" for n in range(1, len(items) + 1)]


def test_checklist_submission_items() -> None:
    items = build_checklist(tender(), [], [], [], now=NOW)
    texts = [i.item for i in items]
    assert texts[0].startswith("Submit the bid before 21 Dec 2026")  # shown in IST
    assert "₹1.5 lakh" in texts[1] and "EMD" in texts[1]
    assert "drafted cover letter" in texts[2]


def test_past_deadline_is_a_blocker() -> None:
    items = build_checklist(
        tender(bid_deadline=NOW - timedelta(hours=1), emd_amount=None), [], [], [], now=NOW
    )
    assert items[0].status is ChecklistStatus.BLOCKER
    assert items[0].action == "The deadline has passed."
    assert not any("EMD" in i.item for i in items)


def test_only_verified_medium_and_high_risks_are_listed() -> None:
    def risk(rid: str, severity: Severity, verified: bool) -> Risk:
        return Risk(id=rid, severity=severity, clause=f"Clause {rid}", explanation="why",
                    source_document_id=None, source_page=5, source_quote="q",
                    citation_verified=verified)  # fmt: skip

    risks = [
        risk("K1", Severity.HIGH, True),
        risk("K2", Severity.LOW, True),
        risk("K3", Severity.MEDIUM, False),
    ]
    items = [i for i in build_checklist(tender(), [], [], risks, now=NOW) if i.kind == "risk"]
    assert [i.item for i in items] == ["Clause K1 (high risk)"]
    assert items[0].source_page == 5


def test_amounts_in_indian_units() -> None:
    text = "Turnover ₹53.0 lakh; EMD Rs. 1,50,000; value INR 2 Crores; Rs 40 Lakhs."
    assert [v for _, v in amounts_in(text)] == [
        Decimal("5300000"),
        Decimal("150000"),
        Decimal("20000000"),
        Decimal("4000000"),
    ]


def test_identifiers_do_not_double_count_the_pan_inside_a_gstin() -> None:
    text = "GSTIN 07ABCDE1234F1Z5, Udyam UDYAM-DL-07-0012345, PAN ABCDE1234F"
    assert identifiers_in(text) == ["07ABCDE1234F1Z5", "UDYAM-DL-07-0012345", "ABCDE1234F"]


def test_unsupported_facts_flags_invented_numbers_only() -> None:
    known_ids = {"07ABCDE1234F1Z5"}
    known_amounts = [Decimal("5296000"), Decimal("150000")]
    body = (
        "GSTIN 07ABCDE1234F1Z5. Average turnover ₹53.0 lakh. EMD Rs. 1,50,000. "
        "GSTIN 29ZZZZZ9999Z1Z9. Order value Rs. 12,34,567."
    )
    assert unsupported_facts(body, known_ids, known_amounts) == [
        "29ZZZZZ9999Z1Z9",
        "Rs. 12,34,567",
    ]
