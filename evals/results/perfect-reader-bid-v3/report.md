# TenderScout eval results

- **Model:** `fake-llm` · **prompt set:** `bid-v3` · **run:** `perfect-reader`
- **Dataset:** 40 synthetic tenders x companies strong, medium, weak = 120 analyses (0 crashed)
- **Written:** 2026-12-12 18:40 UTC by `evals/run_evals.py`

## Summary

| Metric | All | Core | Hard |
|---|---|---|---|
| Requirement extraction: precision | 100% | 100% | 100% |
| Requirement extraction: recall | 97% | 100% | 90% |
| Requirement extraction: F1 | 99% | 100% | 95% |
| Numbers read right (turnover, net worth, experience) | 100% | 100% | 100% |
| Mandatory / optional read right | 100% | 100% | 100% |
| Corrigenda handled (amendment found, replaced one dropped) | 80% | 100% | 50% |
| Citations whose quote is on the cited page | 100% | 100% | 100% |
| Citations pointing to the labelled document and page | 100% | 100% | 100% |
| Check status right (met / not met / missing doc / unclear) | 99% | 100% | 96% |
| **Verdict accuracy** (bid / needs review / no bid) | **95%** | **100%** | **80%** |
| Unsafe bids (said bid, should be no bid) | 0 | 0 | 0 |
| Missed bids (said no bid, should be bid) | 3 | 0 | 3 |
| Latency per analysis: mean / p95 | 2.6 s / 3.0 s | 2.6 s / 3.0 s | 2.5 s / 2.7 s |
| LLM calls per analysis (mean) | 2.5 | 2.5 | 2.6 |
| Tokens per analysis: input / output (mean) | 3,080 / 572 | 2,547 / 578 | 4,676 / 552 |
| Analyses (crashed) | 120 (0) | 90 (0) | 30 (0) |
| Cost per analysis | $0.0000 | | |

Verdict accuracy by company: strong 95%, medium 95%, weak 95%.

## Verdicts

| expected \ got | bid | needs_review | no_bid | crashed |
|---|---|---|---|---|
| bid | 37 | 2 | 3 | 0 |
| needs_review | 0 | 24 | 0 | 0 |
| no_bid | 0 | 1 | 53 | 0 |

## Extraction by category

| Category | Precision | Recall |
|---|---|---|
| certificate | 100% | 99% |
| experience | 100% | 97% |
| financial | 100% | 95% |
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
| T31 | 48 pages; criteria on pages 9, 27 and 44, more text than the context budget. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T32 | Eligibility page is a poor scan: skewed and speckled. | 0% | ✗ needs_review (want bid) | ✗ needs_review (want bid) | ✗ needs_review (want no_bid) |
| T33 | Alternative experience rules as percentages of the estimated cost. | 100% | ✗ no_bid (want bid) | ✓ no_bid | ✓ no_bid |
| T34 | Trap: a turnover criterion for the OEM, not the bidder. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T35 | Turnover and experience waived for Micro and Small Enterprises. | 100% | ✓ bid | ✗ no_bid (want bid) | ✗ no_bid (want bid) |
| T36 | Amounts in a 'Rs. in Lakhs' column; experience split over sub-clauses. | 100% | ✓ bid | ✓ no_bid | ✓ no_bid |
| T37 | Corrigendum changes one value inside the criteria table. | 100% | ✓ bid | ✓ bid | ✓ no_bid |
| T38 | 30 pages; criteria only by cross-reference to Annexure-II; 20% penalties. | 100% | ✓ needs_review | ✓ needs_review | ✓ no_bid |
| T39 | 20 pages; the corrigendum lowering turnover is a poor scan. | 67% | ✓ bid | ✓ bid | ✓ no_bid |
| T40 | Trap: ISO 27001 is not ISO 9001; seven-year experience window. | 100% | ✓ needs_review | ✓ no_bid | ✓ no_bid |

## Wrong verdicts and missed requirements

- **T32 / medium**: verdict needs_review, expected bid. missed R1 Average annual turnover of at least Rs. 30 Lakhs over 3 years; R2 1 similar order(s) of Rs. 20 Lakhs each in 5 years for government clients; R3 Valid GST registration certificate
- **T32 / strong**: verdict needs_review, expected bid. missed R1 Average annual turnover of at least Rs. 30 Lakhs over 3 years; R2 1 similar order(s) of Rs. 20 Lakhs each in 5 years for government clients; R3 Valid GST registration certificate
- **T32 / weak**: verdict needs_review, expected no_bid. missed R1 Average annual turnover of at least Rs. 30 Lakhs over 3 years; R2 1 similar order(s) of Rs. 20 Lakhs each in 5 years for government clients; R3 Valid GST registration certificate
- **T33 / strong**: verdict no_bid, expected bid
- **T35 / medium**: verdict no_bid, expected bid
- **T35 / weak**: verdict no_bid, expected bid
- **T39 / medium**: missed R4 Average annual turnover of at least Rs. 70 Lakhs over 3 years
- **T39 / strong**: missed R4 Average annual turnover of at least Rs. 70 Lakhs over 3 years
- **T39 / weak**: missed R4 Average annual turnover of at least Rs. 70 Lakhs over 3 years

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
