"""Turn stored results into what the web app shows: labels, headlines, statuses.

Pure functions, no DB and no LLM, so every word on screen is reproducible and
unit-tested (tests/test_presenters.py). The frontend only renders these; it
never re-derives a recommendation, so the API and the UI can't disagree.
"""

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

from db.models.enums import AnalysisStatus, ParseStatus, Recommendation

EXPIRING_WITHIN_DAYS = 60  # a certificate this close to expiry needs renewing now

DocStatus = Literal["valid", "expiring", "expired", "no_expiry"]

PdfStatus = Literal["none", "available", "processing", "parsed", "rejected", "failed"]


def pdf_status(
    parse_statuses: Sequence[ParseStatus | str], downloadable: bool = False
) -> PdfStatus:
    """Whether a tender can be analysed: it needs a parsed PDF, or one we can fetch.

    "available": no PDF stored yet, but the portal serves it publicly (GeM), so
    the analysis downloads it first. "none": the person must attach it (the
    portal wants a login or CAPTCHA, or the tender has no document link).
    "rejected": the uploaded PDF didn't look like a tender (ingestion/tender_check.py);
    the uploader can override it.
    """
    statuses = {ParseStatus(s) for s in parse_statuses}
    if ParseStatus.PARSED in statuses:
        return "parsed"
    if statuses & {ParseStatus.PENDING, ParseStatus.PROCESSING}:
        return "processing"
    if ParseStatus.REJECTED in statuses:
        return "rejected"
    if ParseStatus.FAILED in statuses:
        return "failed"
    return "available" if downloadable else "none"


def document_status(valid_until: date | None, today: date) -> tuple[DocStatus, int | None]:
    """(status, days left). Days left is negative once expired."""
    if valid_until is None:
        return "no_expiry", None
    days = (valid_until - today).days
    if days < 0:
        return "expired", days
    if days <= EXPIRING_WITHIN_DAYS:
        return "expiring", days
    return "valid", days


EligibilityStatus = Literal[
    "not_analysed", "analysing", "failed", "eligible", "missing_docs", "not_eligible", "review"
]


class Eligibility(BaseModel):
    status: EligibilityStatus
    label: str
    analysis_id: str | None = None


def _active(requirements: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {r["id"]: r for r in requirements if not r.get("superseded_by")}


def _criterion(req: Mapping[str, Any]) -> str:
    """A one-word name for what a requirement is about: 'turnover', 'ISO', ..."""
    match req.get("category"):
        case "financial":
            return "turnover" if req.get("min_turnover_inr") is not None else "net worth"
        case "experience":
            return "experience"
        case "certificate":
            doc = req.get("doc_type")
            return {"iso": "ISO", "gst": "GST", "oem_authorization": "OEM letter"}.get(
                doc or "", "certificate"
            )
    return "eligibility"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _blocking(row: Any) -> list[Mapping[str, Any]]:
    """Mandatory, active, verified requirements whose check is not_met."""
    reqs = _active(row.requirements)
    out = []
    for res in row.check_results:
        req = reqs.get(res.get("requirement_id"))
        if (
            req
            and req.get("mandatory", True)
            and res.get("status") == "not_met"
            and req.get("citation_verified")
            and not req.get("conflicts_with")
        ):
            out.append(req)
    return out


def _notable_risks(row: Any) -> int:
    return sum(
        1
        for k in row.risks
        if k.get("severity") in ("high", "medium") and k.get("citation_verified")
    )


def eligibility(row: Any | None) -> Eligibility:
    """The chip in the matched-tenders table, from the latest analysis row."""
    if row is None:
        return Eligibility(status="not_analysed", label="Not analysed")
    aid = str(row.id)
    if (
        row.status in (AnalysisStatus.PENDING, AnalysisStatus.RUNNING)
        and row.recommendation is None
    ):
        return Eligibility(status="analysing", label="Analysing…", analysis_id=aid)
    if row.status is AnalysisStatus.FAILED:
        return Eligibility(status="failed", label="Analysis failed", analysis_id=aid)
    if row.recommendation is Recommendation.NO_BID:
        blocking = _blocking(row)
        why = f" · {_criterion(blocking[0])}" if blocking else ""
        return Eligibility(status="not_eligible", label=f"Not eligible{why}", analysis_id=aid)
    if missing := len(row.missing_documents):
        return Eligibility(
            status="missing_docs", label=f"{_plural(missing, 'document')} missing", analysis_id=aid
        )
    if row.recommendation is Recommendation.BID:
        risks = _notable_risks(row)
        label = f"Eligible · {_plural(risks, 'risk')}" if risks else "Eligible"
        return Eligibility(status="eligible", label=label, analysis_id=aid)
    return Eligibility(status="review", label="Needs review", analysis_id=aid)


def headline(row: Any) -> str | None:
    """The recommendation panel's title: what to do, in one line."""
    if row.recommendation is None:
        return None
    reqs = _active(row.requirements)
    results = {r.get("requirement_id"): r for r in row.check_results}
    high = sum(1 for k in row.risks if k.get("severity") == "high" and k.get("citation_verified"))
    if row.recommendation is Recommendation.BID:
        return f"Bid, but check {_plural(high, 'high risk')}" if high else "Bid"
    if row.recommendation is Recommendation.NO_BID:
        blocking = _blocking(row)
        what = _criterion(blocking[0]) if blocking else "a mandatory rule"
        return f"Don't bid: you don't meet the {what} requirement"
    if any(r.get("conflicts_with") for r in reqs.values()):
        return "Ask the buyer first: the tender contradicts itself"
    open_mandatory = [
        rid
        for rid, r in reqs.items()
        if r.get("mandatory", True) and results.get(rid, {}).get("status") != "met"
    ]
    missing = len(row.missing_documents)
    unverified = any(r.get("citation_verified") is False for r in reqs.values())
    if missing and len(open_mandatory) <= missing and not high and not unverified:
        docs = "one missing document" if missing == 1 else f"{missing} missing documents"
        return f"Bid, after you get {docs}"
    if open_mandatory:
        return f"Review first: {_plural(len(open_mandatory), 'rule')} to confirm"
    return "Review first"
