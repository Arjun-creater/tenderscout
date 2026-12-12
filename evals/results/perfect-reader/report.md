# TenderScout eval results

- **Model:** `fake-llm` · **prompt set:** `bid-v3` · **run:** `perfect-reader`
- **Dataset:** 30 synthetic tenders x companies strong, medium, weak = 90 analyses (0 crashed)
- **Written:** 2026-12-12 17:30 UTC by `evals/run_evals.py`

## Summary

| Metric | Value |
|---|---|
| Requirement extraction: precision | 100% |
| Requirement extraction: recall | 100% |
| Requirement extraction: F1 | 100% |
| Numbers read right (turnover, net worth, experience) | 100% |
| Mandatory / optional read right | 100% |
| Corrigenda handled (amendment found, replaced criterion dropped) | 100% |
| Citations whose quote is on the cited page | 100% |
| Citations pointing to the labelled document and page | 100% |
| Check status right (met / not met / missing doc / unclear) | 100% |
| **Verdict accuracy** (bid / needs review / no bid) | **100%** |
| Unsafe bids (said bid, should be no bid) | 0 |
| Missed bids (said no bid, should be bid) | 0 |
| Latency per analysis: mean / p50 / p95 | 2.6 s / 2.6 s / 3.0 s |
| LLM calls per analysis (mean) | 2.5 |
| Tokens per analysis: input / output (mean) | 2,547 / 578 |
| Cost per analysis (mean) | $0.0000 |

Verdict accuracy by company: strong 100%, medium 100%, weak 100%.

## Verdicts

| expected \ got | bid | needs_review | no_bid | crashed |
|---|---|---|---|---|
| bid | 30 | 0 | 0 | 0 |
| needs_review | 0 | 19 | 0 | 0 |
| no_bid | 0 | 0 | 41 | 0 |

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
| T03 | Experience from any client type (private counts). | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T04 | Small tender every company can bid for. | 100% | ✓ bid | ✓ bid | ✓ bid |
| T05 | Corrigendum lowers the turnover threshold: only the amended one counts. | 100% | ✓ bid | ✓ needs_review | ✓ no_bid |
| T06 | The eligibility page is a scan with no text layer: needs OCR. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T07 | Main tender and annexure give different turnover thresholds (contradiction). | 100% | ✓ bid | ✓ needs_review | ✓ no_bid |
| T08 | High-risk terms: blacklisting and 20% liquidated damages. | 100% | ✓ needs_review | ✓ no_bid | ✓ no_bid |
| T09 | Large tender: turnover, net worth and high-value experience in a table. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T10 | Even the strong company lacks a second AMC order. | 100% | ✓ no_bid | ✓ no_bid | ✓ no_bid |
| T11 | Long document: criteria on page 7, after five pages of boilerplate. | 100% | ✓ bid | ✓ needs_review | ✓ no_bid |
| T12 | BoQ with rupee amounts that are not requirements (distractors). | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T13 | An optional (preferred) criterion that must not block a bid. | 100% | ✓ bid | ✓ bid | ✓ bid |
| T14 | Corrigendum adds a new criterion (OEM authorisation). | 100% | ✓ bid | ✓ needs_review | ✓ no_bid |
| T15 | Criteria only in an annexure; main tender just points to it. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T16 | Location criterion no profile field can check. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T17 | High-risk term: termination without compensation. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T18 | Almost no criteria: everyone can bid. | 100% | ✓ bid | ✓ bid | ✓ bid |
| T19 | Turnover over five years; the profiles have three, so a person must check. | 100% | ✓ needs_review | ✓ needs_review | ✓ needs_review |
| T20 | Financial documents as certificates. | 100% | ✓ bid | ✓ bid | ✓ needs_review |
| T21 | Corrigendum that only extends the deadline: criteria unchanged. | 100% | ✓ bid | ✓ needs_review | ✓ no_bid |
| T22 | Amount written in words as well as digits. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T23 | Crore with decimals (INR 1.25 Crore). | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T24 | High-risk: unlimited liability, 25% penalties. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T25 | Seven-year experience window. | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T26 | Net worth and turnover together in a table. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T27 | Main tender asks for two orders, the annexure for three. | 100% | ✓ needs_review | ✓ no_bid | ✓ no_bid |
| T28 | Scanned corrigendum lowers the experience value. | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T29 | Work outside every company's field. | 100% | ✓ no_bid | ✓ no_bid | ✓ no_bid |
| T30 | Many criteria at once, including two only a person can check. | 100% | ✓ needs_review | ✓ no_bid | ✓ no_bid |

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
