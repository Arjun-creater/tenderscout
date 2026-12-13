"""Checker decision functions (pure, no DB) and the scoring rules."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from agents.nodes.checkers import check_certificate, check_financial, decide_experience
from agents.prompts.experience_similarity_v1 import ProjectJudgement
from agents.scoring import assess, manual_results
from agents.state import (
    CheckResult,
    CheckStatus,
    Requirement,
    RequirementCategory,
    Risk,
    Severity,
)
from db.models.enums import ClientType, CompanyDocType, Recommendation
from mcp_servers.company_mcp.schemas import (
    CompanyDocumentInfo,
    CompanyProfile,
    FinancialYearTurnover,
    PastProjectInfo,
)

DOC = uuid.uuid4()


def req(id: str = "R1", category: str = "financial", **kw: Any) -> Requirement:
    base: dict[str, Any] = {
        "source_document_id": DOC,
        "source_page": 2,
        "source_quote": "quoted words from the tender",
        "citation_verified": True,
        "text": "a requirement",
    }
    base.update(kw)
    return Requirement(id=id, category=RequirementCategory(category), **base)


def profile(turnovers: list[int], net_worth: int | None = 2_300_000) -> CompanyProfile:
    years = ["2024-25", "2023-24", "2022-23", "2021-22"]
    return CompanyProfile(
        company_id=uuid.uuid4(),
        name="Test Co",
        gstin=None,
        pan=None,
        udyam_no=None,
        msme_category=None,
        state=None,
        operating_states=[],
        sectors=[],
        keywords=[],
        annual_turnover=[
            FinancialYearTurnover(financial_year=y, turnover=Decimal(t))
            for y, t in zip(years, turnovers, strict=False)
        ],
        average_turnover_last_3_fy=None,
        turnover_years_used=[],
        turnover_note=None,
        net_worth=Decimal(net_worth) if net_worth is not None else None,
        document_count=0,
        past_project_count=0,
        open_flag_count=0,
    )


# --- financial ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("turnovers", "minimum", "status"),
    [
        ([6_100_000, 5_600_000, 4_200_000], 4_000_000, CheckStatus.MET),  # avg 53L vs 40L
        ([6_100_000, 5_600_000, 4_200_000], 5_300_000, CheckStatus.MET),  # exactly equal
        ([6_100_000, 5_600_000, 4_200_000], 20_000_000, CheckStatus.NOT_MET),  # vs 2 crore
        ([6_100_000], 4_000_000, CheckStatus.UNCLEAR),  # 1 of 3 years on record
        ([], 4_000_000, CheckStatus.MISSING_DOC),
    ],
)
def test_turnover(turnovers: list[int], minimum: int, status: CheckStatus) -> None:
    r = check_financial(req(min_turnover_inr=minimum, turnover_years=3), profile(turnovers))
    assert r.status is status
    assert r.source_page == 2 and r.source_quote  # carried over from the requirement
    if status is CheckStatus.MISSING_DOC:
        assert r.missing_doc_type is CompanyDocType.AUDITED_FINANCIALS


def test_turnover_uses_only_the_latest_years_asked_for() -> None:
    # Latest 2 years average 58.5L; the old 10L year must not drag it down.
    p = profile([6_100_000, 5_600_000, 1_000_000])
    r = check_financial(req(min_turnover_inr=5_500_000, turnover_years=2), p)
    assert r.status is CheckStatus.MET
    assert "58.5 lakh" in r.evidence[0].description


def test_worst_sub_check_wins() -> None:
    p = profile([6_100_000, 5_600_000, 4_200_000], net_worth=1_000_000)
    r = check_financial(req(min_turnover_inr=4_000_000, min_net_worth_inr=5_000_000), p)
    assert r.status is CheckStatus.NOT_MET
    assert "meets" in r.reason and "below" in r.reason


def test_no_threshold_is_unclear_not_met() -> None:
    assert check_financial(req(), profile([1])).status is CheckStatus.UNCLEAR


# --- certificates ----------------------------------------------------------------


def doc(doc_type: CompanyDocType, status: str, until: date | None = None) -> CompanyDocumentInfo:
    return CompanyDocumentInfo(
        document_id=uuid.uuid4(),
        doc_type=doc_type,
        title=f"{doc_type} doc",
        issued_on=None,
        valid_until=until,
        status=status,
        days_until_expiry=None,
    )


def test_certificates() -> None:
    docs = [
        doc(CompanyDocType.GST, "no_expiry"),
        doc(CompanyDocType.ISO, "expired", date(2026, 11, 1)),
        doc(CompanyDocType.ISO, "expired", date(2025, 1, 1)),
    ]
    gst = check_certificate(req(category="certificate", doc_type=CompanyDocType.GST), docs)
    iso = check_certificate(req(category="certificate", doc_type=CompanyDocType.ISO), docs)
    oem = check_certificate(
        req(category="certificate", doc_type=CompanyDocType.OEM_AUTHORIZATION), docs
    )
    unknown = check_certificate(req(category="certificate"), docs)

    assert gst.status is CheckStatus.MET and gst.evidence
    assert iso.status is CheckStatus.MISSING_DOC
    assert "2026-11-01" in iso.reason  # the latest expired copy is reported
    assert iso.missing_doc_type is CompanyDocType.ISO
    assert oem.status is CheckStatus.MISSING_DOC and "No oem_authorization" in oem.reason
    assert unknown.status is CheckStatus.UNCLEAR


def iso_doc(title: str) -> CompanyDocumentInfo:
    return doc(CompanyDocType.ISO, "valid", date(2030, 1, 1)).model_copy(update={"title": title})


def iso_req(text: str) -> Requirement:
    return req(category="certificate", doc_type=CompanyDocType.ISO, text=text)


def test_an_iso_requirement_needs_the_same_standard() -> None:
    q9001 = iso_doc("ISO 9001:2015 certificate")
    # The hard-suite trap: a 9001 certificate does not meet a 27001 requirement,
    # nor a merged "9001 and 27001" one.
    r27001 = check_certificate(iso_req("Valid ISO/IEC 27001:2022 certificate"), [q9001])
    assert r27001.status is CheckStatus.MISSING_DOC
    assert "Missing: ISO 27001" in r27001.reason and "on file: ISO 9001" in r27001.reason
    both = check_certificate(iso_req("Valid ISO 9001:2015 and ISO/IEC 27001 certificates"), [q9001])
    assert both.status is CheckStatus.MISSING_DOC
    # Held: met, with only the matching certificate as evidence.
    q27001 = iso_doc("ISO-27001 information security")
    ok = check_certificate(iso_req("ISO 9001 and ISO/IEC 27001"), [q9001, q27001])
    assert ok.status is CheckStatus.MET and len(ok.evidence) == 2
    assert (
        check_certificate(iso_req("ISO 9001"), [q9001, q27001])
        .evidence[0]
        .description.startswith("ISO 9001")
    )


def test_iso_without_a_standard_on_either_side() -> None:
    vague = iso_doc("Quality certificate")
    asked = check_certificate(iso_req("Valid ISO 14001 certificate"), [vague])
    assert asked.status is CheckStatus.UNCLEAR  # which standard is it? a person looks
    # No standard named in the tender: any valid ISO certificate is enough, as before.
    assert check_certificate(iso_req("Valid ISO certificate"), [vague]).status is CheckStatus.MET


# --- experience ------------------------------------------------------------------


def project(title: str, certified: bool = True) -> PastProjectInfo:
    return PastProjectInfo(
        project_id=uuid.uuid4(),
        title=title,
        client_name="Govt dept",
        client_type=ClientType.STATE_GOVT,
        is_government=True,
        value=Decimal(2_500_000),
        start_date=None,
        end_date=date(2026, 1, 1),
        description=None,
        has_completion_certificate=certified,
    )


def judged(*pairs: tuple[PastProjectInfo, str]) -> dict[str, ProjectJudgement]:
    return {
        str(p.project_id): ProjectJudgement(project_ref="P", similar=v, reason="r")
        for p, v in pairs
    }


def test_experience_decisions() -> None:
    r2 = req(category="experience", min_similar_projects=2)
    a, b, c = project("desktops"), project("laptops"), project("ups", certified=False)

    assert decide_experience(r2, [], {}).status is CheckStatus.NOT_MET
    met = decide_experience(r2, [a, b], judged((a, "yes"), (b, "yes")))
    assert met.status is CheckStatus.MET and len(met.evidence) == 2

    # Similar enough, but one lacks a completion certificate -> fixable
    missing = decide_experience(r2, [a, c], judged((a, "yes"), (c, "yes")))
    assert missing.status is CheckStatus.MISSING_DOC
    assert missing.missing_doc_type is CompanyDocType.EXPERIENCE_CERT

    unclear = decide_experience(r2, [a, b], judged((a, "yes"), (b, "unclear")))
    assert unclear.status is CheckStatus.UNCLEAR

    not_met = decide_experience(r2, [a, b], judged((a, "yes"), (b, "no")))
    assert not_met.status is CheckStatus.NOT_MET
    # A project the model didn't judge counts as unclear, never as similar.
    assert decide_experience(r2, [a, b], judged((a, "yes"))).status is CheckStatus.UNCLEAR


# --- scoring --------------------------------------------------------------------


def result(r: Requirement, status: CheckStatus, **kw: Any) -> CheckResult:
    return CheckResult.for_requirement(r, "financial", status, "because", **kw)


def risk(severity: Severity, verified: bool = True) -> Risk:
    return Risk(
        id="K1",
        severity=severity,
        clause="LD",
        explanation="e",
        source_document_id=DOC,
        source_page=4,
        source_quote="q" * 20,
        citation_verified=verified,
    )


def test_all_met_is_bid_with_full_score() -> None:
    r1, r2 = req("R1"), req("R2", mandatory=False)
    a = assess([r1, r2], [result(r1, CheckStatus.MET), result(r2, CheckStatus.MET)], [], [], [])
    assert a.recommendation is Recommendation.BID
    assert a.score == 100.0
    assert a.reasons == []


def test_verified_mandatory_not_met_is_no_bid() -> None:
    r1 = req("R1")
    a = assess([r1], [result(r1, CheckStatus.NOT_MET)], [], [], [])
    assert a.recommendation is Recommendation.NO_BID
    assert a.score == 0.0


def test_unverified_not_met_is_review_not_no_bid() -> None:
    r1 = req("R1", citation_verified=False)
    a = assess([r1], [result(r1, CheckStatus.NOT_MET)], [], [], [])
    assert a.recommendation is Recommendation.NEEDS_REVIEW
    assert a.unverified_citations == ["R1"]


def test_optional_not_met_does_not_block() -> None:
    r1, r2 = req("R1"), req("R2", mandatory=False)
    a = assess([r1, r2], [result(r1, CheckStatus.MET), result(r2, CheckStatus.NOT_MET)], [], [], [])
    assert a.recommendation is Recommendation.BID
    assert a.score == pytest.approx(100 * 2 / 3, abs=0.1)


@pytest.mark.parametrize(
    ("status", "risks", "errors"),
    [
        (CheckStatus.UNCLEAR, [], []),
        (CheckStatus.MISSING_DOC, [], []),
        (CheckStatus.MET, [risk(Severity.HIGH)], []),
        (CheckStatus.MET, [risk(Severity.LOW, verified=False)], []),
        (CheckStatus.MET, [], ["risk_analyzer: failed"]),
    ],
    ids=["unclear", "missing-doc", "high-risk", "unverified-risk", "node-error"],
)
def test_needs_review_triggers(status: CheckStatus, risks: list[Risk], errors: list[str]) -> None:
    r1 = req("R1")
    a = assess([r1], [result(r1, status)], risks, [], errors)
    assert a.recommendation is Recommendation.NEEDS_REVIEW
    assert a.reasons


def test_no_requirements_is_review() -> None:
    a = assess([], [], [], [], [])
    assert a.recommendation is Recommendation.NEEDS_REVIEW
    assert a.score == 0.0


def test_manual_results_cover_unchecked_requirements_once() -> None:
    tech = req("R1", category="technical")
    fin = req("R2")
    lost = req("R3", category="certificate")  # its branch returned nothing
    extra = manual_results([tech, fin, lost], [result(fin, CheckStatus.MET)])
    assert [(r.requirement_id, r.checker, r.status) for r in extra] == [
        ("R1", "manual", CheckStatus.UNCLEAR),
        ("R3", "manual", CheckStatus.UNCLEAR),
    ]
    assert "person" in extra[0].reason and "No result" in extra[1].reason
