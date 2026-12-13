"""What the web app shows: eligibility chips, headlines, document expiry. Pure code."""

import uuid
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

from apps.api.presenters import document_status, eligibility, headline, pdf_status
from db.models.enums import AnalysisStatus, Recommendation

TODAY = date(2026, 12, 12)


def test_document_status() -> None:
    assert document_status(None, TODAY) == ("no_expiry", None)
    assert document_status(TODAY + timedelta(days=200), TODAY) == ("valid", 200)
    assert document_status(TODAY + timedelta(days=35), TODAY) == ("expiring", 35)
    assert document_status(TODAY, TODAY) == ("expiring", 0)
    assert document_status(TODAY - timedelta(days=1), TODAY) == ("expired", -1)


def req(rid: str, category: str = "certificate", **kw: Any) -> dict[str, Any]:
    return {"id": rid, "category": category, "mandatory": True, "citation_verified": True} | kw


def res(rid: str, status: str) -> dict[str, Any]:
    return {"requirement_id": rid, "status": status}


def row(
    recommendation: Recommendation | None,
    requirements: list[dict[str, Any]] = (),  # type: ignore[assignment]
    results: list[dict[str, Any]] = (),  # type: ignore[assignment]
    *,
    status: AnalysisStatus = AnalysisStatus.AWAITING_DECISION,
    missing: int = 0,
    risks: list[dict[str, Any]] = (),  # type: ignore[assignment]
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        status=status,
        recommendation=recommendation,
        requirements=list(requirements),
        check_results=list(results),
        missing_documents=[{"doc_type": "iso"}] * missing,
        risks=list(risks),
    )


def risk(severity: str, verified: bool = True) -> dict[str, Any]:
    return {"severity": severity, "citation_verified": verified}


def test_pdf_status() -> None:
    assert pdf_status([]) == "none"  # a listing without its PDF, from a closed portal
    assert pdf_status([], downloadable=True) == "available"  # GeM: fetched when analysed
    assert pdf_status(["parsed"], downloadable=True) == "parsed"
    assert pdf_status(["failed", "pending"]) == "processing"
    assert pdf_status(["failed"]) == "failed"
    # One readable document is enough (e.g. the main PDF parsed, a corrigendum failed).
    assert pdf_status(["failed", "parsed"]) == "parsed"
    # Not a tender (uploads only): the uploader is told why, and can override.
    assert pdf_status(["rejected"]) == "rejected"
    assert pdf_status(["rejected", "failed"]) == "rejected"
    assert pdf_status(["rejected", "pending"]) == "processing"  # "Analyse anyway" running
    assert pdf_status(["rejected", "parsed"]) == "parsed"


def test_eligibility_chip() -> None:
    assert eligibility(None).label == "Not analysed"
    running = row(None, status=AnalysisStatus.RUNNING)
    assert eligibility(running).status == "analysing"
    assert eligibility(row(None, status=AnalysisStatus.FAILED)).status == "failed"

    turnover = req("R1", "financial", min_turnover_inr=1)
    no_bid = row(Recommendation.NO_BID, [turnover], [res("R1", "not_met")])
    assert eligibility(no_bid).label == "Not eligible · turnover"

    missing = row(Recommendation.NEEDS_REVIEW, [req("R1")], [res("R1", "missing_doc")], missing=1)
    assert eligibility(missing).label == "1 document missing"

    risky = row(Recommendation.BID, risks=[risk("high"), risk("medium"), risk("low")])
    assert eligibility(risky).label == "Eligible · 2 risks"
    # An unverified risk quote is not shown as a risk.
    assert eligibility(row(Recommendation.BID, risks=[risk("high", False)])).label == "Eligible"
    assert eligibility(row(Recommendation.NEEDS_REVIEW)).label == "Needs review"
    assert eligibility(no_bid).analysis_id == str(no_bid.id)


def test_headline() -> None:
    assert headline(row(None, status=AnalysisStatus.RUNNING)) is None
    assert headline(row(Recommendation.BID)) == "Bid"
    assert headline(row(Recommendation.BID, risks=[risk("high")])) == "Bid, but check 1 high risk"

    exp = req("R1", "experience", min_similar_projects=2)
    assert (
        headline(row(Recommendation.NO_BID, [exp], [res("R1", "not_met")]))
        == "Don't bid: you don't meet the experience requirement"
    )

    one_missing = row(
        Recommendation.NEEDS_REVIEW,
        [req("R1"), req("R2")],
        [res("R1", "missing_doc"), res("R2", "met")],
        missing=1,
    )
    assert headline(one_missing) == "Bid, after you get one missing document"

    contradiction = row(
        Recommendation.NEEDS_REVIEW,
        [req("R1", conflicts_with=["R2"]), req("R2", conflicts_with=["R1"])],
        [res("R1", "met"), res("R2", "not_met")],
    )
    assert headline(contradiction) == "Ask the buyer first: the tender contradicts itself"

    unclear = row(
        Recommendation.NEEDS_REVIEW,
        [req("R1"), req("R2", "technical")],
        [res("R1", "met"), res("R2", "unclear")],
    )
    assert headline(unclear) == "Review first: 1 rule to confirm"


def test_superseded_requirements_are_ignored() -> None:
    replaced = req("R2", "financial", min_turnover_inr=1, superseded_by="R1")
    r = row(
        Recommendation.BID, [req("R1", "financial", min_turnover_inr=1), replaced],
        [res("R1", "met")],
    )  # fmt: skip
    assert headline(r) == "Bid"
