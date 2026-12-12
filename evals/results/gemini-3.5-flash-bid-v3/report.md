# TenderScout eval results

- **Model:** `gemini-3.5-flash` · **prompt set:** `bid-v3` · **run:** `gemini-3.5-flash-bid-v3`
- **Dataset:** 2 synthetic tenders x companies strong, medium, weak = 6 analyses (0 crashed)
- **Written:** 2026-12-12 18:55 UTC by `evals/run_evals.py`

## Summary

| Metric | All | Core |
|---|---|---|
| Requirement extraction: precision | 100% | 100% |
| Requirement extraction: recall | 100% | 100% |
| Requirement extraction: F1 | 100% | 100% |
| Numbers read right (turnover, net worth, experience) | 100% | 100% |
| Mandatory / optional read right | 100% | 100% |
| Corrigenda handled (amendment found, replaced one dropped) | n/a | n/a |
| Citations whose quote is on the cited page | 100% | 100% |
| Citations pointing to the labelled document and page | 100% | 100% |
| Check status right (met / not met / missing doc / unclear) | 100% | 100% |
| **Verdict accuracy** (bid / needs review / no bid) | **100%** | **100%** |
| Unsafe bids (said bid, should be no bid) | 0 | 0 |
| Missed bids (said no bid, should be bid) | 0 | 0 |
| Latency per analysis: mean / p95 | 55.1 s / 76.7 s | 55.1 s / 76.7 s |
| LLM calls per analysis (mean) | 2.7 | 2.7 |
| Tokens per analysis: input / output (mean) | 2,823 / 5,354 | 2,823 / 5,354 |
| Analyses (crashed) | 6 (0) | 6 (0) |
| Cost per analysis | $0.0000 | |

Verdict accuracy by company: strong 100%, medium 100%, weak 100%.

## Verdicts

| expected \ got | bid | needs_review | no_bid | crashed |
|---|---|---|---|---|
| bid | 1 | 0 | 0 | 0 |
| needs_review | 0 | 1 | 0 | 0 |
| no_bid | 0 | 0 | 4 | 0 |

## Extraction by category

| Category | Precision | Recall |
|---|---|---|
| certificate | 100% | 100% |
| experience | 100% | 100% |
| financial | 100% | 100% |
| manual | 100% | 100% |

## Per tender

| Tender | What it tests | Recall | strong | medium | weak |
|---|---|---|---|---|---|
| T01 | Baseline: plain-text criteria, one optional (EMD exemption). | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T02 | Criteria in a ruled table; a technical criterion only a person can check. | 100% | ✓ needs_review | ✓ no_bid | ✓ no_bid |

## Wrong verdicts and missed requirements

None.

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
