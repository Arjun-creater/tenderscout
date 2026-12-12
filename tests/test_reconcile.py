"""Phase 5.1: reconciling requirements, contradictions in scoring and the
checklist, and the drafts' compliance check. Pure code: no DB, no LLM."""

import uuid
from typing import Any

from agents.nodes.bid_docs import build_checklist, compliance_issues
from agents.reconcile import conflict_groups, reconcile
from agents.scoring import assess
from agents.state import (
    ChecklistStatus,
    CheckResult,
    CheckStatus,
    Requirement,
    RequirementCategory,
)
from db.models.enums import CompanyDocType, Recommendation
from tests.test_bid_docs import NOW, tender

MAIN, ANNEXURE, CORRIGENDUM = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
FIN, EXP, CERT = (
    RequirementCategory.FINANCIAL,
    RequirementCategory.EXPERIENCE,
    RequirementCategory.CERTIFICATE,
)


def req(rid: str, category: RequirementCategory, page: int = 1, **kw: Any) -> Requirement:
    fields: dict[str, Any] = {
        "text": f"Requirement {rid}",
        "source_document_id": MAIN,
        "source_page": page,
        "source_quote": "quote",
        "citation_verified": True,
    }
    fields.update(kw)
    return Requirement(id=rid, category=category, **fields)


def turnover(rid: str, inr: int, **kw: Any) -> Requirement:
    return req(rid, FIN, min_turnover_inr=inr, turnover_years=3, **kw)


def experience(rid: str, orders: int, value: int, **kw: Any) -> Requirement:
    return req(rid, EXP, min_similar_projects=orders, min_project_value_inr=value, **kw)


def by_id(reqs: list[Requirement]) -> dict[str, Requirement]:
    return {r.id: r for r in reqs}


def result(r: Requirement, status: CheckStatus) -> CheckResult:
    return CheckResult.for_requirement(r, "financial", status, f"{status} reason")


# --- reconcile -------------------------------------------------------------------------


def test_corrigendum_replaces_the_original_it_amends() -> None:
    # The real-run bug: ₹40 lakh (corrigendum) and ₹2 crore (annexure) both kept.
    out = by_id(
        reconcile(
            [
                turnover("R1", 4_000_000, from_corrigendum=True, source_document_id=CORRIGENDUM),
                turnover("R2", 20_000_000, source_document_id=ANNEXURE, page=7),
            ]
        )
    )
    assert out["R1"].active
    assert out["R2"].superseded_by == "R1"
    assert "corrigendum" in (out["R2"].superseded_reason or "")
    assert out["R1"].conflicts_with == [] and out["R2"].conflicts_with == []


def test_corrigendum_with_an_unverified_quote_replaces_nothing() -> None:
    out = by_id(
        reconcile(
            [
                turnover("R1", 4_000_000, from_corrigendum=True, citation_verified=False),
                turnover("R2", 20_000_000, page=7),
            ]
        )
    )
    assert out["R2"].active


def test_corrigendum_adding_a_new_criterion_leaves_others_alone() -> None:
    out = by_id(
        reconcile(
            [
                req("R1", FIN, min_net_worth_inr=1_000_000, from_corrigendum=True),
                turnover("R2", 20_000_000),
            ]
        )
    )
    assert out["R1"].active and out["R2"].active


def test_duplicate_certificate_keeps_the_mandatory_copy() -> None:
    # The real run listed ISO twice.
    out = by_id(
        reconcile(
            [
                req("R1", CERT, doc_type=CompanyDocType.ISO, mandatory=False),
                req("R2", CERT, doc_type=CompanyDocType.ISO, page=4),
                req("R3", CERT, doc_type=CompanyDocType.GST),
            ]
        )
    )
    assert out["R1"].superseded_by == "R2"
    assert out["R2"].active and out["R3"].active


def test_different_values_on_different_pages_contradict() -> None:
    # The real run: an annexure asks for 3 orders of ₹40 lakh, Section 2.2 for 2 of ₹20 lakh.
    reqs = reconcile(
        [
            experience("R1", 2, 2_000_000, page=2),
            experience("R2", 3, 4_000_000, page=9, source_document_id=ANNEXURE),
        ]
    )
    assert by_id(reqs)["R1"].conflicts_with == ["R2"]
    assert conflict_groups(reqs) == [["R1", "R2"]]


def test_alternatives_on_the_same_page_are_not_a_contradiction() -> None:
    # "three orders of 40%, or two of 50%, or one of 80%": one clause, one page.
    reqs = reconcile([experience("R1", 3, 4_000_000), experience("R2", 2, 5_000_000)])
    assert conflict_groups(reqs) == []


def test_model_label_links_what_the_rules_cannot_compare() -> None:
    reqs = reconcile(
        [
            req("R1", RequirementCategory.TECHNICAL, conflict_label="service centre"),
            req("R2", RequirementCategory.TECHNICAL, conflict_label="Service centre ", page=6),
            req("R3", RequirementCategory.TECHNICAL),
        ]
    )
    assert conflict_groups(reqs) == [["R1", "R2"]]


def test_model_label_is_ignored_when_a_corrigendum_settles_it() -> None:
    reqs = reconcile(
        [
            req("R1", RequirementCategory.OTHER, conflict_label="x", from_corrigendum=True),
            req("R2", RequirementCategory.OTHER, conflict_label="x", page=6),
        ]
    )
    assert conflict_groups(reqs) == []


def test_reconcile_does_not_mutate_its_input() -> None:
    original = [turnover("R1", 1, from_corrigendum=True), turnover("R2", 2, page=5)]
    reconcile(original)
    assert original[1].superseded_by is None


# --- scoring ---------------------------------------------------------------------------


def contradiction() -> list[Requirement]:
    return reconcile(
        [
            experience("R1", 2, 2_000_000, page=2),
            experience("R2", 3, 4_000_000, page=9, source_document_id=ANNEXURE),
        ]
    )


def test_contradiction_met_one_way_is_a_question_not_a_no_bid() -> None:
    reqs = contradiction()
    a = assess(
        reqs,
        [result(reqs[0], CheckStatus.MET), result(reqs[1], CheckStatus.NOT_MET)],
        [],
        [],
        [],
    )
    assert a.recommendation is Recommendation.NEEDS_REVIEW
    assert a.conflicts == [["R1", "R2"]]
    (reason,) = a.reasons
    assert "states this requirement differently" in reason and "p. 2" in reason and "p. 9" in reason
    assert "pre-bid query" in reason


def test_contradiction_failed_every_way_is_still_a_no_bid() -> None:
    reqs = contradiction()
    a = assess(
        reqs,
        [result(reqs[0], CheckStatus.NOT_MET), result(reqs[1], CheckStatus.NOT_MET)],
        [],
        [],
        [],
    )
    assert a.recommendation is Recommendation.NO_BID


def test_contradiction_met_every_way_needs_nothing() -> None:
    reqs = contradiction()
    a = assess(
        reqs, [result(reqs[0], CheckStatus.MET), result(reqs[1], CheckStatus.MET)], [], [], []
    )
    assert a.recommendation is Recommendation.BID


def test_superseded_requirement_is_not_scored() -> None:
    reqs = reconcile(
        [turnover("R1", 4_000_000, from_corrigendum=True), turnover("R2", 20_000_000, page=7)]
    )
    # Only R1 gets checked (checkers skip replaced requirements).
    a = assess(reqs, [result(reqs[0], CheckStatus.MET)], [], [], [])
    assert a.recommendation is Recommendation.BID
    assert a.score == 100.0
    assert a.superseded == ["R2"]
    assert "1 of 1 requirements met" in a.summary


# --- checklist -------------------------------------------------------------------------


def test_checklist_has_one_item_per_contradiction_and_no_replaced_ones() -> None:
    reqs = contradiction() + reconcile(
        [turnover("R3", 4_000_000, from_corrigendum=True), turnover("R4", 20_000_000, page=7)]
    )
    results = [
        result(reqs[0], CheckStatus.MET),
        result(reqs[1], CheckStatus.NOT_MET),
        result(reqs[2], CheckStatus.MET),
    ]
    items = [i for i in build_checklist(tender(), reqs, results, [], now=NOW)]
    req_items = [i for i in items if i.kind == "requirement"]
    assert [i.requirement_id for i in req_items] == ["R1", "R3"]
    conflict = req_items[0]
    assert conflict.status is ChecklistStatus.CHECK_MANUALLY
    assert "p. 2" in conflict.item and "p. 9" in conflict.item
    assert "pre-bid query" in (conflict.action or "")
    assert not any(i.status is ChecklistStatus.BLOCKER for i in items)


# --- compliance check on drafts --------------------------------------------------------


def open_and_met() -> tuple[list[Requirement], list[CheckResult]]:
    r1, r2 = turnover("R1", 4_000_000), req("R2", CERT, doc_type=CompanyDocType.ISO)
    return [r1, r2], [result(r1, CheckStatus.MET), result(r2, CheckStatus.NOT_MET)]


def test_blanket_claim_is_flagged_while_a_requirement_is_not_met() -> None:
    reqs, results = open_and_met()
    # The exact sentence from the v1 real run.
    body = "We confirm that we meet the eligible criteria laid down in the tender."
    (issue,) = compliance_issues(body, reqs, results)
    assert "meet the eligible criteria" in issue and "R2" in issue


def test_blanket_claim_is_fine_when_everything_is_met() -> None:
    reqs, results = open_and_met()
    results[1] = result(reqs[1], CheckStatus.MET)
    body = "We fulfil all the qualifying requirements of the tender."
    assert compliance_issues(body, reqs, results) == []


def test_negated_and_specific_statements_are_not_flagged() -> None:
    reqs, results = open_and_met()
    body = (
        "We do not yet meet all the eligibility criteria.\n"
        "We meet the turnover requirement (tender p. 1)."
    )
    assert compliance_issues(body, reqs, results) == []


def test_table_row_marked_complies_must_match_the_check() -> None:
    reqs, results = open_and_met()
    body = (
        "| Id | Requirement | Position |\n|---|---|---|\n"
        "| R1 | Turnover | Complies (tender p. 1) |\n"
        "| R2 | ISO 9001 | Complies (tender p. 3) |\n"
    )
    (issue,) = compliance_issues(body, reqs, results)
    assert issue.startswith("R2 is marked as complying") and "not_met" in issue

    honest = body.replace("| R2 | ISO 9001 | Complies", "| R2 | ISO 9001 | Does not comply")
    assert compliance_issues(honest, reqs, results) == []
