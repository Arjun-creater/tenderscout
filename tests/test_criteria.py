"""MSE waivers and either/or criteria (agents/criteria.py), and how
reconcile and scoring treat them."""

import uuid
from datetime import date
from typing import Any

from agents.criteria import resolve_alternatives, waiver_result
from agents.reconcile import reconcile
from agents.scoring import assess
from agents.state import CheckResult, CheckStatus, Requirement
from db.models.enums import CompanyDocType, MsmeCategory, Recommendation
from mcp_servers.company_mcp.schemas import CompanyDocumentInfo, CompanyProfile
from tests.test_reconcile import experience, result, turnover

MSE = [MsmeCategory.MICRO, MsmeCategory.SMALL]


def profile(category: MsmeCategory | None) -> CompanyProfile:
    # Only msme_category matters to a waiver; required fields get neutral values.
    values: dict[str, Any] = {
        "company_id": uuid.uuid4(),
        "name": "Test Co",
        "msme_category": category,
    }
    for name, field in CompanyProfile.model_fields.items():
        if name not in values and field.is_required():
            values[name] = [] if "list" in str(field.annotation) else None
    values |= {"document_count": 0, "past_project_count": 0, "open_flag_count": 0}
    return CompanyProfile.model_validate(values)


def udyam(status: str = "no_expiry") -> CompanyDocumentInfo:
    return CompanyDocumentInfo(
        document_id=uuid.uuid4(),
        doc_type=CompanyDocType.UDYAM,
        title="Udyam registration",
        issued_on=date(2020, 1, 1),
        valid_until=None if status == "no_expiry" else date(2024, 1, 1),
        status=status,
        days_until_expiry=None,
    )


# --- waivers ---------------------------------------------------------------------


def test_waiver_applies_to_a_listed_category_with_udyam() -> None:
    req = turnover("R1", 10_000_000, waived_for=MSE)
    res = waiver_result(req, profile(MsmeCategory.MICRO), [udyam()], "financial")
    assert res is not None and res.status is CheckStatus.MET
    assert "Waived for micro" in res.reason


def test_no_waiver_without_a_valid_udyam_or_outside_the_categories() -> None:
    req = turnover("R1", 10_000_000, waived_for=MSE)
    assert waiver_result(req, profile(MsmeCategory.MICRO), [], "financial") is None
    assert waiver_result(req, profile(MsmeCategory.MICRO), [udyam("expired")], "financial") is None
    assert waiver_result(req, profile(MsmeCategory.MEDIUM), [udyam()], "financial") is None
    assert waiver_result(req, profile(None), [udyam()], "financial") is None
    plain = turnover("R2", 10_000_000)
    assert waiver_result(plain, profile(MsmeCategory.MICRO), [udyam()], "financial") is None


# --- alternatives ----------------------------------------------------------------


def options(**kw: Any) -> list[Requirement]:
    # "3 works of 40 lakh, or 2 of 50 lakh, or 1 of 80 lakh", over two pages.
    return [
        experience("R1", 3, 4_000_000, alternative_group="experience", **kw),
        experience("R2", 2, 5_000_000, alternative_group="Experience ", page=4, **kw),
        experience("R3", 1, 8_000_000, alternative_group="experience", page=4, **kw),
    ]


def test_the_best_met_option_is_kept_and_the_others_set_aside() -> None:
    reqs = options()
    results = [result(reqs[0], CheckStatus.NOT_MET), result(reqs[1], CheckStatus.MET),
               result(reqs[2], CheckStatus.UNCLEAR)]  # fmt: skip
    out = {r.id: r for r in resolve_alternatives(reqs, results)}
    assert out["R2"].active
    assert out["R1"].superseded_by == out["R3"].superseded_by == "R2"
    assert "only one option is needed" in (out["R1"].superseded_reason or "")
    a = assess(list(out.values()), results, [], [], [])
    assert a.recommendation is Recommendation.BID


def test_ties_prefer_a_verified_quote_then_the_first_option() -> None:
    reqs = options()
    reqs[0] = reqs[0].model_copy(update={"citation_verified": False})
    results = [result(r, CheckStatus.NOT_MET) for r in reqs]
    out = resolve_alternatives(reqs, results)
    assert [r.id for r in out if r.active] == ["R2"]
    # Failing every option is still a failure.
    assert assess(out, results, [], [], []).recommendation is Recommendation.NO_BID


def test_requirements_outside_a_group_are_untouched() -> None:
    reqs = [turnover("R1", 10_000_000), *options()[:1]]
    results = [result(r, CheckStatus.MET) for r in reqs]
    assert resolve_alternatives(reqs, results) == reqs


def test_a_set_aside_option_asks_for_no_documents() -> None:
    reqs = options()
    missing = CheckResult.for_requirement(
        reqs[0], "experience", CheckStatus.MISSING_DOC, "No completion certificate.",
        missing_doc_type=CompanyDocType.EXPERIENCE_CERT,
    )  # fmt: skip
    results = [missing, result(reqs[1], CheckStatus.MET), result(reqs[2], CheckStatus.NOT_MET)]
    a = assess(resolve_alternatives(reqs, results), results, [], [], [])
    assert a.missing_documents == [] and a.recommendation is Recommendation.BID


def test_options_on_different_pages_are_not_a_contradiction() -> None:
    assert all(not r.conflicts_with for r in reconcile(options()))
    # Without the label, different values on different pages still are.
    plain = [r.model_copy(update={"alternative_group": None}) for r in options()]
    assert any(r.conflicts_with for r in reconcile(plain))
