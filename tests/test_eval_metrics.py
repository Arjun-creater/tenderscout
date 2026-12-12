"""Eval scoring: pairing predictions with labels, and the summary numbers."""

from datetime import date
from typing import Any

from evals.metrics import RunScore, pair, percentile, score_run, summarize
from evals.schema import ExpectedRequirement, load_companies, load_tenders

TENDERS = {t.id: t for t in load_tenders()}
COMPANIES = load_companies()


def label(**kw: Any) -> ExpectedRequirement:
    base: dict[str, Any] = {"id": "R1", "document": "main", "page": 1, "quote": "q", "text": "t"}
    return ExpectedRequirement(**(base | kw))


def pred(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"id": "R1", "category": "financial", "text": "", "mandatory": True}
    return base | kw


TURNOVER_50L = label(kind="turnover", min_turnover_inr=5_000_000, turnover_years=3)
TURNOVER_1CR = label(id="R2", kind="turnover", min_turnover_inr=10_000_000, turnover_years=3)


def test_misread_amount_still_pairs_but_numbers_are_wrong() -> None:
    p = pair([pred(min_turnover_inr=4_000_000, turnover_years=3)], [TURNOVER_50L])
    assert len(p.pairs) == 1 and not p.missed and not p.unmatched_predictions


def test_two_versions_of_a_criterion_pair_by_their_numbers() -> None:
    # Predictions in the "wrong" order: each must still land on its own label.
    preds = [
        pred(id="R1", min_turnover_inr=10_000_000, turnover_years=3),
        pred(id="R2", min_turnover_inr=5_000_000, turnover_years=3),
    ]
    p = pair(preds, [TURNOVER_50L, TURNOVER_1CR])
    assert {(x.pred["id"], x.label.id) for x in p.pairs} == {("R1", "R2"), ("R2", "R1")}


def test_one_clause_with_turnover_and_net_worth_counts_twice() -> None:
    net_worth = label(id="R2", kind="net_worth", min_net_worth_inr=2_000_000)
    both = pred(min_turnover_inr=5_000_000, turnover_years=3, min_net_worth_inr=2_000_000)
    p = pair([both], [TURNOVER_50L, net_worth])
    assert len(p.pairs) == 2 and p.predicted_units == 2


def test_certificates_pair_by_document_type_only() -> None:
    iso = label(kind="certificate", doc_type="iso")
    p = pair([pred(category="certificate", doc_type="gst")], [iso])
    assert not p.pairs and p.missed == [iso]


def test_manual_criteria_need_overlapping_words() -> None:
    office = label(kind="technical", text="Registered office in Karnataka", quote="office")
    unrelated = pred(category="technical", text="Bids must be submitted online")
    related = pred(id="R2", category="other", text="Bidder's registered office is in Karnataka")
    assert not pair([unrelated], [office]).pairs
    assert pair([unrelated, related], [office]).pairs[0].pred["id"] == "R2"


def _record(tender: str, company: str, **kw: Any) -> dict[str, Any]:
    t = TENDERS[tender]
    return {
        "tender": tender,
        "company": company,
        "expected": str(t.expected[company]),  # type: ignore[index]
        "documents": {"d-main": "main", "d-corr": "corrigendum"},
    } | kw


def _as_prediction(lab: ExpectedRequirement, doc: str, page: int) -> dict[str, Any]:
    category = {"turnover": "financial", "net_worth": "financial"}.get(lab.kind, lab.kind)
    return {
        "id": lab.id,
        "category": category,
        "text": lab.text,
        "source_quote": lab.quote,
        "source_page": page,
        "source_document_id": doc,
        "citation_verified": True,
        "mandatory": lab.mandatory,
        "superseded_by": None,
        **lab.model_dump(include={"min_turnover_inr", "turnover_years", "min_similar_projects",
                                  "min_project_value_inr", "experience_years",
                                  "government_clients_only", "doc_type"}, mode="json"),
    }  # fmt: skip


def test_score_run_on_a_corrigendum_tender() -> None:
    """T05: the corrigendum lowers turnover. Keeping the old threshold is 'stale'."""
    t = TENDERS["T05"]
    old, *_ = [r for r in t.requirements if r.superseded]
    preds = [
        _as_prediction(r, "d-corr" if r.document == "corrigendum" else "d-main", r.page)
        for r in t.active
    ]
    good = score_run(
        _record("T05", "medium", requirements=preds, recommendation="needs_review"),
        t,
        COMPANIES["medium"],
        date(2026, 1, 1),
    )
    assert (good.matched, good.expected_count, good.predicted_units) == (3, 3, 3)
    assert good.page_right == 3 and good.verified == 3 and good.corrigendum_ok is True

    stale = score_run(
        _record(
            "T05", "medium", requirements=[*preds, _as_prediction(old, "d-main", old.page)],
            recommendation="no_bid",
        ),
        t, COMPANIES["medium"], date(2026, 1, 1),
    )  # fmt: skip
    assert stale.stale == 1 and stale.corrigendum_ok is False
    assert stale.predicted_units == 4 and stale.matched == 3


def _score(expected: str, got: str | None, error: str | None = None) -> RunScore:
    return RunScore(
        tender="T01", company="strong", expected=expected, got=got, error=error,
        expected_count=4, predicted_units=4, matched=4, stale=0, params_right=2,
        params_checked=2, mandatory_right=4, page_right=4, verified=4, active_predicted=4,
        status_right=4, by_family={"financial": (1, 1, 1)}, latency_s=10.0,
        input_tokens=1000, output_tokens=100, llm_calls=3, cost_usd=None,
    )  # fmt: skip


def test_summary_counts_crashes_as_wrong_and_flags_unsafe_bids() -> None:
    s = summarize(
        [
            _score("bid", "bid"),
            _score("no_bid", "bid"),  # unsafe
            _score("bid", "no_bid"),  # missed
            _score("needs_review", None, error="LLMError: boom"),
        ]
    )
    assert s.runs == 4 and s.crashed == 1
    assert s.verdict_accuracy == 0.25
    assert s.unsafe_bids == 1 and s.missed_bids == 1
    assert s.confusion[("needs_review", "crashed")] == 1
    assert s.precision == 1.0 and s.cost_mean is None


def test_percentile_is_nearest_rank() -> None:
    values = [float(v) for v in range(1, 21)]
    assert percentile(values, 50) == 10 and percentile(values, 95) == 19
    assert percentile([], 50) is None
