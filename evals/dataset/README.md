# Eval dataset

40 synthetic tenders (30 core, 10 hard) and 3 synthetic companies, with the answers a careful
reader would give. Everything here is made up: no real tender, buyer or company.

```
companies.yaml        the three eval companies: strong, medium, weak
tenders/T01..T40.yaml one file per tender: its text AND its labels
pdfs/T01/main.pdf     the tender rendered to PDF (also annexure.pdf, corrigendum.pdf)
author.py             how the core tenders were written (edit specs here, not the YAML)
hard.py               the hard suite, T31-T40
```

`make eval-dataset` regenerates the YAML and PDFs from `author.py`;
`tests/test_eval_dataset.py` checks they agree.

## A tender file

```yaml
id: T05
title: Supply of desktops to 30 schools
organization: Zilla Parishad Kolhapur
value_inr: 9000000
deadline_days: 30            # bid deadline, days after the eval runs
tests: "Corrigendum lowers the turnover threshold: only the amended one counts."
documents:                   # the text, page by page; rendered by evals/render.py
  - kind: main               # main | annexure | corrigendum
    pages:
      - blocks: [{type: heading, text: ...}, {type: para, text: ...}, {type: table, rows: ...}]
        scanned: false       # true: rendered as an image, so the pipeline must OCR it
        noisy: false         # with scanned: a poor scan (skewed, speckled, 150 dpi)
requirements:                # what extraction should find
  - id: R1
    kind: turnover           # turnover | net_worth | experience | certificate | technical | other
    text: Average annual turnover of at least Rs. 1 Crore over 3 years
    document: main
    page: 3                  # page within that document: what a citation must point to
    quote: "Average annual turnover of the bidding firm ... Rs. 1,00,00,000/- ..."
    superseded: true         # replaced by the corrigendum: a correct analysis drops it
    min_turnover_inr: 10000000
    turnover_years: 3
  - id: R4
    kind: turnover
    document: corrigendum
    page: 1
    min_turnover_inr: 6000000
    ...
high_risk: false             # has a clause the risk policy calls high
expected:                    # the right recommendation for each company
  strong: bid
  medium: needs_review       # its ISO certificate has expired
  weak: no_bid               # turnover too low
```

Other fields, when relevant: `mandatory: false` (optional criteria),
`conflict_group` (two versions of one criterion that contradict each other),
experience parameters (`min_similar_projects`, `min_project_value_inr`,
`experience_years`, `government_clients_only`, and `work_kinds`: which
project kinds count as similar work) and `doc_type` for certificates.

The hard suite (`suite: hard`) adds two:

- `alternative_group`: requirements that are options, not all required
  ("3 works of 40% OR 2 of 50% OR 1 of 80%"). The company is judged on the
  option it meets best.
- `waived_for: [micro, small]`: the criterion doesn't apply to an enterprise
  of that category holding a valid Udyam certificate (the MSE exemption from
  turnover and experience in Indian public procurement).

## The hard suite

The first runs showed the core 30 are too clean: a cheap model scored the same
as the perfect reader. T31-T40 are built around how real readings go wrong:
long tenders (20-48 pages of general conditions) with the criteria scattered
or only cross-referenced to an annexure; noisy scans of the eligibility page
or the corrigendum; a corrigendum that changes one cell of the criteria table;
amounts in a "Rs. in Lakhs" column; alternative criteria; MSE waivers; and
traps such as ISO 27001 where ISO 9001 is asked for, or a turnover criterion
that applies to the OEM, not the bidder. Reports show core and hard in separate columns,
because an average over both would hide the hard cases.

Even the perfect reader doesn't reach 100% here (80% verdict accuracy), and
that is the point: it shows what the pipeline outside the LLM can't do yet.

- Noisy scans (T32, T39): OCR changes the text, so a correct quote can't be
  matched to the page. The citation is unverified and the verdict falls back
  to needs_review: safe, but not the answer.
- Alternatives (T33) and waivers (T35): the checkers treat every criterion as
  mandatory for everyone, so they wrongly say no_bid. Both are on the
  future-work list.

## Where the expected verdicts come from

Not typed by hand. `evals/oracle.py` runs the system's own deterministic
checkers and scoring policy (`agents/scoring.py`) on the labels, standing in
only for the LLM steps: the labels are a perfect reading of the tender, and
`work_kinds` decide which past projects count as similar. So a wrong verdict in
an eval run is an error in reading or judging, not a disagreement about policy.
If the policy changes, `tests/test_eval_dataset.py` fails until the dataset is
regenerated, and the diff of `expected:` lines shows what the change did.

## Why synthetic

Labels must be exact (page, quote, every number), runs must be repeatable, and
tender PDFs can't be fetched from portals here. The tenders are written to be
hard in the ways real ones are: criteria in tables, in annexures, on scanned
pages and deep in long documents; corrigenda that change, add or don't change
criteria; contradictions between the main tender and an annexure; amounts as
`Rs. 50 Lakhs`, `Rs. 50,00,000/-`, `INR 1.25 Crore` and in words; EMD,
estimated cost and BoQ prices that are not requirements; high-risk terms.

The limits: the same author wrote the system and the dataset, so it can share
blind spots; and generated text is cleaner than real tenders. Adding real,
hand-labelled public tenders in this same format is the next step.
