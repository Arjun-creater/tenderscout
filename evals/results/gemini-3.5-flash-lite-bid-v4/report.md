# TenderScout eval results

- **Model:** `gemini-3.5-flash-lite` · **prompt set:** `bid-v4` · **run:** `gemini-3.5-flash-lite-bid-v4`
- **Dataset:** 10 synthetic tenders x companies strong, medium, weak = 30 analyses (0 crashed)
- **Written:** 2026-12-13 03:49 UTC by `evals/run_evals.py`

## Summary

| Metric | All | Hard |
|---|---|---|
| Requirement extraction: precision | 95% | 95% |
| Requirement extraction: recall | 98% | 98% |
| Requirement extraction: F1 | 96% | 96% |
| Numbers read right (turnover, net worth, experience) | 99% | 99% |
| Mandatory / optional read right | 100% | 100% |
| Corrigenda handled (amendment found, replaced one dropped) | 100% | 100% |
| Citations whose quote is on the cited page | 100% | 100% |
| Citations pointing to the labelled document and page | 100% | 100% |
| Check status right (met / not met / missing doc / unclear) | 97% | 97% |
| **Verdict accuracy** (bid / needs review / no bid) | **93%** | **93%** |
| Unsafe bids (said bid, should be no bid) | 0 | 0 |
| Missed bids (said no bid, should be bid) | 1 | 1 |
| Latency per analysis: mean / p95 | 7.7 s / 9.9 s | 7.7 s / 9.9 s |
| LLM calls per analysis (mean) | 2.7 | 2.7 |
| Tokens per analysis: input / output (mean) | 4,890 / 1,585 | 4,890 / 1,585 |
| Analyses (crashed) | 30 (0) | 30 (0) |
| Cost per analysis | $0.0000 | |

Verdict accuracy by company: strong 90%, medium 90%, weak 100%.

## Verdicts

| expected \ got | bid | needs_review | no_bid | crashed |
|---|---|---|---|---|
| bid | 11 | 0 | 1 | 0 |
| needs_review | 0 | 5 | 0 | 0 |
| no_bid | 0 | 1 | 12 | 0 |

## Extraction by category

| Category | Precision | Recall |
|---|---|---|
| certificate | 98% | 94% |
| experience | 95% | 100% |
| financial | 100% | 100% |
| manual | 50% | 100% |

## Per tender

| Tender | What it tests | Recall | strong | medium | weak |
|---|---|---|---|---|---|
| T31 | 48 pages; criteria on pages 9, 27 and 44, more text than the context budget. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T32 | Eligibility page is a poor scan: skewed and speckled. | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T33 | Alternative experience rules as percentages of the estimated cost. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T34 | Trap: a turnover criterion for the OEM, not the bidder. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T35 | Turnover and experience waived for Micro and Small Enterprises. | 100% | ✗ no_bid (want bid) | ✓ bid | ✓ bid |
| T36 | Amounts in a 'Rs. in Lakhs' column; experience split over sub-clauses. | 100% | ✓ bid | ✗ needs_review (want no_bid) | ✓ no_bid |
| T37 | Corrigendum changes one value inside the criteria table. | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T38 | 30 pages; criteria only by cross-reference to Annexure-II; 20% penalties. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T39 | 20 pages; the corrigendum lowering turnover is a poor scan. | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T40 | Trap: ISO 27001 is not ISO 9001; seven-year experience window. | 80% | ✓ needs_review | ✓ no_bid | ✓ no_bid |

## Wrong verdicts and missed requirements

- **T35 / strong**: verdict no_bid, expected bid
- **T36 / medium**: verdict needs_review, expected no_bid
- **T40 / medium**: missed R4 Valid ISO/IEC 27001:2022 (information security) certificate
- **T40 / strong**: missed R4 Valid ISO/IEC 27001:2022 (information security) certificate
- **T40 / weak**: missed R4 Valid ISO/IEC 27001:2022 (information security) certificate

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
