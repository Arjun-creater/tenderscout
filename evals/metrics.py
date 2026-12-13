"""Score eval runs against the labels. Deterministic: no LLM judge.

Pairing predicted requirements with labels
------------------------------------------
Wording differs run to run; the criterion doesn't. So a prediction is paired
with a label by *what it is about* (its key: turnover, net_worth, experience,
certificate:<doc type>, or manual for technical/other conditions a person
checks), then by how well its numbers and wording agree. Within a key, pairs
are chosen greedily, best agreement first, so with two turnover criteria
(a contradiction, or an original and its amendment) each prediction lands on
the one it actually states. A prediction with the wrong amount still pairs:
it found the criterion (extraction recall) but misread it (parameter accuracy).
Those are different failures and are reported separately.

Why not an LLM judge: it would cost money on every eval run, could drift
between runs, and could be talked round by a fluent wrong answer. Keys and
numbers can't.
"""

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agents.state import CheckStatus
from evals.oracle import expected_results
from evals.schema import CompanyKey, EvalCompany, ExpectedRequirement, TenderLabel

MANUAL_MIN_SIMILARITY = 0.15  # "manual" criteria have no numbers: wording must overlap a bit


# --- pairing ------------------------------------------------------------------------------


def label_key(label: ExpectedRequirement) -> str:
    return "manual" if label.kind in ("technical", "other") else label.key


def predicted_keys(req: dict[str, Any]) -> list[str]:
    """What a predicted requirement is about. One item can state two criteria
    (e.g. turnover and net worth in one clause), so it can have two keys."""
    cat = req["category"]
    if cat == "financial":
        keys = []
        if req.get("min_turnover_inr") is not None:
            keys.append("turnover")
        if req.get("min_net_worth_inr") is not None:
            keys.append("net_worth")
        return keys or ["financial:unreadable"]
    if cat == "experience":
        return ["experience"]
    if cat == "certificate":
        return [f"certificate:{req.get('doc_type') or 'other'}"]
    return ["manual"]


def family(key: str) -> str:
    if key in ("turnover", "net_worth") or key.startswith("financial"):
        return "financial"
    return key.split(":")[0]


_WORD = re.compile(r"[a-z0-9]+")


def similarity(a: str, b: str) -> float:
    """Word-set overlap (Jaccard), 0..1."""
    x, y = set(_WORD.findall(a.lower())), set(_WORD.findall(b.lower()))
    return len(x & y) / len(x | y) if x and y else 0.0


def params_match(pred: dict[str, Any], label: ExpectedRequirement, key: str) -> bool:
    """Did the prediction read the criterion's numbers (and flags) right?"""
    if key == "turnover":
        return pred.get("min_turnover_inr") == label.min_turnover_inr and (
            pred.get("turnover_years") or 3
        ) == (label.turnover_years or 3)
    if key == "net_worth":
        return bool(pred.get("min_net_worth_inr") == label.min_net_worth_inr)
    if key == "experience":
        return (
            (pred.get("min_similar_projects") or 1) == label.min_similar_projects
            and pred.get("min_project_value_inr") == label.min_project_value_inr
            and pred.get("experience_years") == label.experience_years
            and bool(pred.get("government_clients_only")) == label.government_clients_only
        )
    return bool(pred.get("mandatory", True)) == label.mandatory


@dataclass
class Pair:
    pred: dict[str, Any]
    label: ExpectedRequirement
    key: str


@dataclass
class Pairing:
    pairs: list[Pair]
    predicted_units: int  # (prediction, key) units: what precision divides by
    unmatched_predictions: list[tuple[dict[str, Any], str]]
    missed: list[ExpectedRequirement]


def pair(predictions: list[dict[str, Any]], labels: list[ExpectedRequirement]) -> Pairing:
    """Pair active predictions with active labels (see the module docstring)."""
    units = [(i, k) for i, p in enumerate(predictions) for k in predicted_keys(p)]
    candidates = []
    for li, label in enumerate(labels):
        lk = label_key(label)
        for pi, k in units:
            if k != lk:
                continue
            p = predictions[pi]
            sim = similarity(
                f"{p.get('text', '')} {p.get('source_quote', '')}", f"{label.text} {label.quote}"
            )
            if k == "manual" and sim < MANUAL_MIN_SIMILARITY:
                continue
            score = 2.0 * params_match(p, label, k) + sim
            candidates.append((score, li, pi, k))
    candidates.sort(key=lambda c: -c[0])
    used_labels: set[int] = set()
    used_units: set[tuple[int, str]] = set()
    pairs = []
    for _, li, pi, k in candidates:
        if li in used_labels or (pi, k) in used_units:
            continue
        used_labels.add(li)
        used_units.add((pi, k))
        pairs.append(Pair(predictions[pi], labels[li], k))
    return Pairing(
        pairs=pairs,
        predicted_units=len(units),
        unmatched_predictions=[(predictions[i], k) for i, k in units if (i, k) not in used_units],
        missed=[label for i, label in enumerate(labels) if i not in used_labels],
    )


def _extracted(req: dict[str, Any], record: dict[str, Any]) -> bool:
    """Counts as an extracted requirement: active, or an either/or option set
    aside only because another option of its group was met better (it was
    read correctly; the company is just judged on the other one)."""
    if req.get("superseded_by") is None:
        return True
    group = (req.get("alternative_group") or "").strip().lower()
    by_id = {r["id"]: r for r in record.get("requirements", [])}
    winner = by_id.get(req["superseded_by"], {})
    return bool(group) and (winner.get("alternative_group") or "").strip().lower() == group


def is_stale(pred: dict[str, Any], key: str, superseded: list[ExpectedRequirement]) -> bool:
    """An unmatched prediction that states a criterion a corrigendum replaced."""
    return any(label_key(s) == key and params_match(pred, s, key) for s in superseded)


# --- per-run scoring -------------------------------------------------------------------


@dataclass
class RunScore:
    tender: str
    company: CompanyKey
    expected: str
    got: str | None  # None: the run crashed
    error: str | None
    expected_count: int
    predicted_units: int
    matched: int
    stale: int
    params_right: int
    params_checked: int
    mandatory_right: int
    page_right: int
    verified: int
    active_predicted: int
    status_right: int
    by_family: dict[str, tuple[int, int, int]]  # family -> (matched, predicted, expected)
    latency_s: float
    input_tokens: int
    output_tokens: int
    llm_calls: int
    cost_usd: float | None
    corrigendum_ok: bool | None = None  # None: the corrigendum changes no criterion
    suite: str = "core"
    missed: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)


def score_run(
    record: dict[str, Any], tender: TenderLabel, company: EvalCompany, today: date
) -> RunScore:
    usage = record.get("usage", [])
    costs = [u["cost_usd"] for u in usage if u.get("cost_usd") is not None]
    base: dict[str, Any] = {
        "tender": tender.id,
        "company": record["company"],
        "expected": record["expected"],
        "got": record.get("recommendation"),
        "error": record.get("error"),
        "expected_count": len(tender.active),
        "latency_s": float(record.get("latency_s", 0.0)),
        "input_tokens": sum(int(u.get("input_tokens", 0)) for u in usage),
        "output_tokens": sum(int(u.get("output_tokens", 0)) for u in usage),
        "llm_calls": len(usage),
        "cost_usd": sum(float(c) for c in costs) if costs else None,
    }
    preds = [r for r in record.get("requirements", []) if _extracted(r, record)]
    p = pair(preds, tender.active)
    superseded = [r for r in tender.requirements if r.superseded]
    docs: dict[str, str] = record.get("documents", {})

    # The check each matched requirement should have got, for this company.
    want = {r.requirement_id: r.status for r in expected_results(tender, company, today)}
    got_status = {r["requirement_id"]: r["status"] for r in record.get("results", [])}

    stale = sum(1 for pr, k in p.unmatched_predictions if is_stale(pr, k, superseded))
    from_corrigendum = [lab for lab in tender.active if lab.document == "corrigendum"]
    matched_ids = {x.label.id for x in p.pairs}
    corrigendum_ok = (
        stale == 0 and all(lab.id in matched_ids for lab in from_corrigendum)
        if from_corrigendum or superseded
        else None
    )
    numeric = [x for x in p.pairs if x.key in ("turnover", "net_worth", "experience")]
    by_family: dict[str, list[int]] = {}
    for f in {family(label_key(lab)) for lab in tender.active} | {
        family(k) for r in preds for k in predicted_keys(r)
    }:
        by_family[f] = [
            sum(1 for x in p.pairs if family(x.key) == f),
            sum(1 for r in preds for k in predicted_keys(r) if family(k) == f),
            sum(1 for lab in tender.active if family(label_key(lab)) == f),
        ]
    return RunScore(
        **base,
        predicted_units=p.predicted_units,
        matched=len(p.pairs),
        stale=stale,
        corrigendum_ok=corrigendum_ok,
        suite=tender.suite,
        params_right=sum(params_match(x.pred, x.label, x.key) for x in numeric),
        params_checked=len(numeric),
        mandatory_right=sum(
            bool(x.pred.get("mandatory", True)) == x.label.mandatory for x in p.pairs
        ),
        page_right=sum(
            docs.get(str(x.pred.get("source_document_id"))) == x.label.document
            and x.pred.get("source_page") == x.label.page
            for x in p.pairs
        ),
        verified=sum(1 for r in preds if r.get("citation_verified") is True),
        active_predicted=len(preds),
        status_right=sum(
            got_status.get(x.pred["id"]) == str(want.get(x.label.id, CheckStatus.UNCLEAR))
            for x in p.pairs
        ),
        by_family={k: (v[0], v[1], v[2]) for k, v in by_family.items()},
        missed=[f"{m.id} {m.text}" for m in p.missed],
        extra=[f"{pr.get('id')} {pr.get('text', '')}"[:120] for pr, _ in p.unmatched_predictions],
    )


# --- totals ---------------------------------------------------------------------------


def ratio(a: float, b: float) -> float | None:
    return a / b if b else None


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..100)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, round(q / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


@dataclass
class Summary:
    runs: int
    crashed: int
    precision: float | None
    recall: float | None
    f1: float | None
    stale: int
    corrigendum_ok: float | None  # share of runs on amending corrigenda handled right
    params_accuracy: float | None
    mandatory_accuracy: float | None
    citation_verified: float | None
    citation_page: float | None
    status_accuracy: float | None
    verdict_accuracy: float | None
    verdict_by_company: dict[str, float | None]
    confusion: Counter[tuple[str, str]]
    unsafe_bids: int  # said bid, should have been no_bid
    missed_bids: int  # said no_bid, should have been bid
    by_family: dict[str, tuple[float | None, float | None]]  # precision, recall
    latency_mean: float | None
    latency_p50: float | None
    latency_p95: float | None
    tokens_in_mean: float | None
    tokens_out_mean: float | None
    calls_mean: float | None
    cost_mean: float | None


def summarize(scores: list[RunScore]) -> Summary:
    ok = [s for s in scores if s.error is None]
    matched = sum(s.matched for s in ok)
    p = ratio(matched, sum(s.predicted_units for s in ok))
    r = ratio(matched, sum(s.expected_count for s in ok))
    f1 = 2 * p * r / (p + r) if p and r else None
    fam: dict[str, list[int]] = {}
    for s in ok:
        for f, (m, pred, exp) in s.by_family.items():
            acc = fam.setdefault(f, [0, 0, 0])
            acc[0] += m
            acc[1] += pred
            acc[2] += exp
    by_company: dict[str, float | None] = {}
    for c in ("strong", "medium", "weak"):
        mine = [s for s in scores if s.company == c]
        by_company[c] = ratio(sum(s.got == s.expected for s in mine), len(mine))
    lat = [s.latency_s for s in ok]
    costs = [s.cost_usd for s in ok if s.cost_usd is not None]
    return Summary(
        runs=len(scores),
        crashed=len(scores) - len(ok),
        precision=p,
        recall=r,
        f1=f1,
        stale=sum(s.stale for s in ok),
        corrigendum_ok=ratio(
            sum(s.corrigendum_ok is True for s in ok),
            sum(s.corrigendum_ok is not None for s in ok),
        ),
        params_accuracy=ratio(sum(s.params_right for s in ok), sum(s.params_checked for s in ok)),
        mandatory_accuracy=ratio(sum(s.mandatory_right for s in ok), matched),
        citation_verified=ratio(sum(s.verified for s in ok), sum(s.active_predicted for s in ok)),
        citation_page=ratio(sum(s.page_right for s in ok), matched),
        status_accuracy=ratio(sum(s.status_right for s in ok), matched),
        # Crashed runs count as wrong: a user would get no answer.
        verdict_accuracy=ratio(sum(s.got == s.expected for s in scores), len(scores)),
        verdict_by_company=by_company,
        confusion=Counter((s.expected, s.got or "crashed") for s in scores),
        unsafe_bids=sum(s.got == "bid" and s.expected == "no_bid" for s in scores),
        missed_bids=sum(s.got == "no_bid" and s.expected == "bid" for s in scores),
        by_family={f: (ratio(m, pr), ratio(m, ex)) for f, (m, pr, ex) in sorted(fam.items())},
        latency_mean=statistics.fmean(lat) if lat else None,
        latency_p50=percentile(lat, 50),
        latency_p95=percentile(lat, 95),
        tokens_in_mean=statistics.fmean(s.input_tokens for s in ok) if ok else None,
        tokens_out_mean=statistics.fmean(s.output_tokens for s in ok) if ok else None,
        calls_mean=statistics.fmean(s.llm_calls for s in ok) if ok else None,
        cost_mean=statistics.fmean(costs) if costs else None,
    )
