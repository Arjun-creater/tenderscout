"""Turn scored runs into a markdown report (evals/results/<run>/report.md)."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from evals.metrics import RunScore, Summary
from evals.schema import COMPANY_KEYS, TenderLabel

VERDICTS = ("bid", "needs_review", "no_bid")


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def num(x: float | None, unit: str = "", digits: int = 1) -> str:
    return "n/a" if x is None else f"{x:,.{digits}f}{unit}"


ROWS: list[tuple[str, Callable[[Summary], str]]] = [
    ("Requirement extraction: precision", lambda s: pct(s.precision)),
    ("Requirement extraction: recall", lambda s: pct(s.recall)),
    ("Requirement extraction: F1", lambda s: pct(s.f1)),
    ("Numbers read right (turnover, net worth, experience)", lambda s: pct(s.params_accuracy)),
    ("Mandatory / optional read right", lambda s: pct(s.mandatory_accuracy)),
    ("Corrigenda handled (amendment found, replaced one dropped)", lambda s: pct(s.corrigendum_ok)),
    ("Citations whose quote is on the cited page", lambda s: pct(s.citation_verified)),
    ("Citations pointing to the labelled document and page", lambda s: pct(s.citation_page)),
    ("Check status right (met / not met / missing doc / unclear)",
     lambda s: pct(s.status_accuracy)),
    ("**Verdict accuracy** (bid / needs review / no bid)",
     lambda s: f"**{pct(s.verdict_accuracy)}**"),
    ("Unsafe bids (said bid, should be no bid)", lambda s: str(s.unsafe_bids)),
    ("Missed bids (said no bid, should be bid)", lambda s: str(s.missed_bids)),
    ("Latency per analysis: mean / p95",
     lambda s: f"{num(s.latency_mean, ' s')} / {num(s.latency_p95, ' s')}"),
    ("LLM calls per analysis (mean)", lambda s: num(s.calls_mean)),
    ("Tokens per analysis: input / output (mean)",
     lambda s: f"{num(s.tokens_in_mean, digits=0)} / {num(s.tokens_out_mean, digits=0)}"),
    ("Analyses (crashed)", lambda s: f"{s.runs} ({s.crashed})"),
]  # fmt: skip


def summary_table(columns: list[tuple[str, Summary]], cost: str) -> str:
    """One column per suite (all / core / hard), one row per metric."""
    names = [n for n, _ in columns]
    lines = ["| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    lines += [f"| {label} | " + " | ".join(f(s) for _, s in columns) + " |" for label, f in ROWS]
    lines.append(f"| Cost per analysis | {cost} |" + " |" * (len(names) - 1))
    return "\n".join(lines)


def cost_text(s: Summary, note: str) -> str:
    return f"${s.cost_mean:.4f}" if s.cost_mean is not None else note


def confusion_table(s: Summary) -> str:
    cols = [*VERDICTS, "crashed"]
    lines = [
        "| expected \\ got | " + " | ".join(cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for e in VERDICTS:
        lines.append(f"| {e} | " + " | ".join(str(s.confusion[(e, g)]) for g in cols) + " |")
    return "\n".join(lines)


def family_table(s: Summary) -> str:
    lines = ["| Category | Precision | Recall |", "|---|---|---|"]
    lines += [f"| {f} | {pct(p)} | {pct(r)} |" for f, (p, r) in s.by_family.items()]
    return "\n".join(lines)


def tender_table(scores: list[RunScore], tenders: dict[str, TenderLabel]) -> str:
    lines = [
        "| Tender | What it tests | Recall | " + " | ".join(COMPANY_KEYS) + " |",
        "|---|---|---|" + "---|" * len(COMPANY_KEYS),
    ]
    by_tender: dict[str, dict[str, RunScore]] = {}
    for s in scores:
        by_tender.setdefault(s.tender, {})[s.company] = s
    for tid in sorted(by_tender):
        runs = by_tender[tid]
        ok = [r for r in runs.values() if r.error is None]
        recall = (
            sum(r.matched for r in ok) / sum(r.expected_count for r in ok)
            if ok and sum(r.expected_count for r in ok)
            else None
        )
        cells = []
        for c in COMPANY_KEYS:
            r = runs.get(c)
            if r is None:
                cells.append("")
            elif r.got == r.expected:
                cells.append(f"✓ {r.got}")
            else:
                cells.append(f"✗ {r.got or 'crashed'} (want {r.expected})")
        lines.append(
            f"| {tid} | {tenders[tid].tests} | {pct(recall)} | " + " | ".join(cells) + " |"
        )
    return "\n".join(lines)


def problems(scores: list[RunScore]) -> str:
    out = []
    for s in sorted(scores, key=lambda x: (x.tender, x.company)):
        if s.error:
            out.append(f"- **{s.tender} / {s.company}** crashed: {s.error}")
        elif s.got != s.expected or s.missed:
            parts = []
            if s.got != s.expected:
                parts.append(f"verdict {s.got}, expected {s.expected}")
            if s.missed:
                parts.append("missed " + "; ".join(s.missed))
            if s.extra:
                parts.append("unmatched " + "; ".join(s.extra[:3]))
            out.append(f"- **{s.tender} / {s.company}**: " + ". ".join(parts))
    return "\n".join(out) or "None."


def render(
    columns: list[tuple[str, Summary]],
    scores: list[RunScore],
    tenders: dict[str, TenderLabel],
    meta: dict[str, Any],
) -> str:
    summary = columns[0][1]  # "all"
    cost = cost_text(summary, meta.get("cost_note", "not priced"))
    companies = ", ".join(meta["companies"])
    dataset = (
        f"{len(tenders)} synthetic tenders x companies {companies} = {summary.runs} analyses "
        f"({summary.crashed} crashed)"
    )
    by_company = ", ".join(f"{c} {pct(v)}" for c, v in summary.verdict_by_company.items())
    return f"""# TenderScout eval results

- **Model:** `{meta["model"]}` · **prompt set:** `{meta["prompt_set"]}` · **run:** `{meta["run"]}`
- **Dataset:** {dataset}
- **Written:** {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `evals/run_evals.py`

## Summary

{summary_table(columns, cost)}

Verdict accuracy by company: {by_company}.

## Verdicts

{confusion_table(summary)}

## Extraction by category

{family_table(summary)}

## Per tender

{tender_table(scores, tenders)}

## Wrong verdicts and missed requirements

{problems(scores)}

## How to read this

- **Extraction** pairs each extracted requirement with a labelled one by what
  it is about and its numbers (evals/metrics.py); precision counts extras,
  recall counts misses. A misread number still counts as found, and shows up in
  "numbers read right" instead.
- **Expected verdicts** come from the system's own checkers and scoring policy
  run on the labels (evals/oracle.py), so a wrong verdict is a reading or
  judging error, not a policy disagreement.
- **Check status** compares each found requirement's check with what it should
  be for that company: it separates "read the tender wrong" from "judged the
  company wrong".
- **Unsafe bids** are the costly error: telling a company to bid on a tender it
  is not eligible for.
"""
