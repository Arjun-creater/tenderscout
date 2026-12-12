"""The eval dataset is internally consistent: labels match the PDFs, and the
expected verdicts are what the current scoring policy gives.

If a test here fails after a policy or wording change, regenerate the
dataset on purpose (`make eval-dataset`) and review the diff: changed
verdicts in the YAML are exactly what the change did to the answer key.
"""

import re
from collections import Counter
from datetime import date

import pymupdf
import pytest

from agents.state import CheckStatus
from db.models.enums import Recommendation
from evals.oracle import expected_results, expected_verdict
from evals.render import pdf_path, render_document
from evals.schema import COMPANY_KEYS, TenderLabel, load_companies, load_tenders

TENDERS = load_tenders()
COMPANIES = load_companies()
TODAY = date(2026, 6, 1)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _page_text(tender: TenderLabel, kind: str, page: int) -> str:
    with pymupdf.open(pdf_path(tender.id, kind)) as doc:
        return _norm(doc[page - 1].get_text())


def test_dataset_shape() -> None:
    assert [t.id for t in TENDERS] == [f"T{i:02d}" for i in range(1, 41)]
    assert [t.id for t in TENDERS if t.suite == "hard"] == [f"T{i}" for i in range(31, 41)]
    assert set(COMPANIES) == set(COMPANY_KEYS)
    assert sum(len(t.active) for t in TENDERS) > 100


@pytest.mark.parametrize("tender", TENDERS, ids=lambda t: t.id)
def test_quotes_are_on_their_pages(tender: TenderLabel) -> None:
    for req in tender.requirements:
        page = tender.document(req.document).pages[req.page - 1]
        if page.scanned:
            # No text layer to search: the quote must be in what was drawn.
            drawn = _norm(
                " ".join(b.text + " ".join(" ".join(r) for r in b.rows) for b in page.blocks)
            )
            assert _norm(req.quote) in drawn, req.id
            assert _page_text(tender, req.document, req.page) == "", "a scan has no text layer"
        else:
            assert _norm(req.quote) in _page_text(tender, req.document, req.page), req.id


@pytest.mark.parametrize("tender", TENDERS, ids=lambda t: t.id)
def test_committed_pdfs_match_the_yaml(tender: TenderLabel) -> None:
    for doc in tender.documents:
        fresh = pymupdf.open(stream=render_document(tender, doc), filetype="pdf")
        with pymupdf.open(pdf_path(tender.id, doc.kind)) as committed:
            assert committed.page_count == fresh.page_count
            for i in range(fresh.page_count):
                assert committed[i].get_text() == fresh[i].get_text(), f"{doc.kind} p.{i + 1}"


@pytest.mark.parametrize("tender", TENDERS, ids=lambda t: t.id)
def test_expected_verdicts_follow_the_policy(tender: TenderLabel) -> None:
    # Any date: the dataset's dates are all relative to the run.
    for today in (date(2026, 1, 1), date(2027, 6, 30)):
        got = {k: expected_verdict(tender, COMPANIES[k], today) for k in COMPANY_KEYS}
        assert got == tender.expected


def test_verdicts_are_spread_across_outcomes() -> None:
    """A dataset where one answer is always right can't tell a good system from a bad one."""
    core = [t for t in TENDERS if t.suite == "core"]
    for key in COMPANY_KEYS:
        counts = Counter(t.expected[key] for t in core)
        assert len(counts) == 3, (key, counts)
    strong = Counter(t.expected["strong"] for t in core)
    assert strong[Recommendation.BID] >= 10


def _tender(tender_id: str) -> TenderLabel:
    return next(t for t in TENDERS if t.id == tender_id)


def test_oracle_waives_criteria_for_micro_and_small_with_udyam() -> None:
    # T35: turnover and experience are waived for MSEs. Nimbus (micro, Udyam)
    # passes on the waiver alone; without it, the ₹1 Cr turnover rule sinks it.
    t35 = _tender("T35")
    weak = COMPANIES["weak"]
    assert expected_verdict(t35, weak, TODAY) == Recommendation.BID
    no_waiver = t35.model_copy(
        update={"requirements": [r.model_copy(update={"waived_for": []}) for r in t35.requirements]}
    )
    assert expected_verdict(no_waiver, weak, TODAY) == Recommendation.NO_BID


def test_oracle_judges_alternatives_on_the_best_one() -> None:
    # T33: "(a) 3 works of 40% OR (b) 2 of 50% OR (c) 1 of 80%". Apex meets
    # some option but not all of them; read as three separate rules, it would fail.
    t33 = _tender("T33")
    strong = COMPANIES["strong"]
    results = {r.requirement_id: r.status for r in expected_results(t33, strong, TODAY)}
    options = [r.id for r in t33.requirements if r.alternative_group == "experience"]
    assert CheckStatus.MET in {results[i] for i in options}
    assert expected_verdict(t33, strong, TODAY) == Recommendation.BID
    all_required = t33.model_copy(
        update={
            "requirements": [
                r.model_copy(update={"alternative_group": None}) for r in t33.requirements
            ]
        }
    )
    if {results[i] for i in options} != {CheckStatus.MET}:
        assert expected_verdict(all_required, strong, TODAY) != Recommendation.BID
