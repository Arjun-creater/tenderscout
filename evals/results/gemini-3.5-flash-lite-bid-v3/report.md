# TenderScout eval results

- **Model:** `gemini-3.5-flash-lite` · **prompt set:** `bid-v3` · **run:** `gemini-3.5-flash-lite-bid-v3`
- **Dataset:** 37 synthetic tenders x companies strong, medium, weak = 109 analyses (0 crashed)
- **Written:** 2026-12-12 18:59 UTC by `evals/run_evals.py`

## Summary

| Metric | All | Core | Hard |
|---|---|---|---|
| Requirement extraction: precision | 99% | 100% | 92% |
| Requirement extraction: recall | 98% | 100% | 91% |
| Requirement extraction: F1 | 98% | 100% | 92% |
| Numbers read right (turnover, net worth, experience) | 100% | 100% | 98% |
| Mandatory / optional read right | 100% | 100% | 100% |
| Corrigenda handled (amendment found, replaced one dropped) | 100% | 100% | 100% |
| Citations whose quote is on the cited page | 99% | 100% | 96% |
| Citations pointing to the labelled document and page | 100% | 100% | 100% |
| Check status right (met / not met / missing doc / unclear) | 99% | 100% | 93% |
| **Verdict accuracy** (bid / needs review / no bid) | **92%** | **99%** | **58%** |
| Unsafe bids (said bid, should be no bid) | 0 | 0 | 0 |
| Missed bids (said no bid, should be bid) | 4 | 0 | 4 |
| Latency per analysis: mean / p95 | 7.3 s / 15.2 s | 7.4 s / 15.2 s | 7.0 s / 7.5 s |
| LLM calls per analysis (mean) | 2.5 | 2.5 | 2.6 |
| Tokens per analysis: input / output (mean) | 2,855 / 1,321 | 2,598 / 1,298 | 4,072 / 1,432 |
| Analyses (crashed) | 109 (0) | 90 (0) | 19 (0) |
| Cost per analysis | $0.0000 | | |

Verdict accuracy by company: strong 89%, medium 89%, weak 97%.

## Verdicts

| expected \ got | bid | needs_review | no_bid | crashed |
|---|---|---|---|---|
| bid | 33 | 2 | 4 | 0 |
| needs_review | 0 | 19 | 2 | 0 |
| no_bid | 0 | 1 | 48 | 0 |

## Extraction by category

| Category | Precision | Recall |
|---|---|---|
| certificate | 98% | 100% |
| experience | 100% | 96% |
| financial | 98% | 100% |
| manual | 100% | 80% |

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
| T15 | Criteria only in an annexure; main tender just points to it. | 100% | ✓ bid | ✗ needs_review (want no_bid) | ✓ no_bid |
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
| T31 | 48 pages; criteria on pages 9, 27 and 44, more text than the context budget. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T32 | Eligibility page is a poor scan: skewed and speckled. | 100% | ✗ needs_review (want bid) | ✗ needs_review (want bid) | ✓ no_bid |
| T33 | Alternative experience rules as percentages of the estimated cost. | 73% | ✗ no_bid (want bid) | ✓ no_bid | ✓ no_bid |
| T34 | Trap: a turnover criterion for the OEM, not the bidder. | 80% | ✗ no_bid (want needs_review) | ✗ no_bid (want needs_review) | ✓ no_bid |
| T35 | Turnover and experience waived for Micro and Small Enterprises. | 100% | ✗ no_bid (want bid) | ✗ no_bid (want bid) | ✗ no_bid (want bid) |
| T36 | Amounts in a 'Rs. in Lakhs' column; experience split over sub-clauses. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T37 | Corrigendum changes one value inside the criteria table. | 100% | ✓ bid |  |  |

## Wrong verdicts and missed requirements

- **T15 / medium**: verdict needs_review, expected no_bid
- **T32 / medium**: verdict needs_review, expected bid
- **T32 / strong**: verdict needs_review, expected bid
- **T33 / medium**: missed R3 2 similar work(s) of at least 50% of Rs. 1 Crore; R4 1 similar work(s) of at least 80% of Rs. 1 Crore
- **T33 / strong**: verdict no_bid, expected bid. missed R3 2 similar work(s) of at least 50% of Rs. 1 Crore; R4 1 similar work(s) of at least 80% of Rs. 1 Crore
- **T34 / medium**: verdict no_bid, expected needs_review. missed R3 OEM (not bidder) turnover of Rs. 500 Crore. unmatched R3 The OEM of the offered desktops must have an average annual turnover of not less than Rs. 500 Crore in the last three; R4 The bidder shall upload the OEM's audited statement.
- **T34 / strong**: verdict no_bid, expected needs_review. missed R3 OEM (not bidder) turnover of Rs. 500 Crore. unmatched R3 The OEM of the offered desktops must have an average annual turnover of not less than Rs. 500 Crore in the last three; R4 The bidder shall upload the OEM's audited financial statement.
- **T34 / weak**: missed R3 OEM (not bidder) turnover of Rs. 500 Crore. unmatched R3 The OEM of the offered desktops must have an average annual turnover of not less than Rs. 500 Crore in the last three; R4 The bidder shall upload the OEM's audited statement.
- **T35 / medium**: verdict no_bid, expected bid
- **T35 / strong**: verdict no_bid, expected bid
- **T35 / weak**: verdict no_bid, expected bid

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
