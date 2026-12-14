# TenderScout

AI bid analysis for Indian small businesses. TenderScout finds government
tenders, checks a company's eligibility against every rule in the tender,
flags risky clauses and recommends **bid / needs review / no bid**. Every
claim cites the tender page it came from, and a person always makes the
final decision.

FastAPI · LangGraph · MCP · Postgres + pgvector · Celery · Next.js. Swappable
LLM: Gemini, Claude or Groq, with a fallback chain, plus a fake LLM for tests.
571 tests (plus 137 web), `mypy --strict`, and an eval suite of 40 labelled tenders.

## The problem

Indian government buyers publish thousands of tenders a day on GeM, CPPP and
state portals, and MSMEs are meant to win a share of them. A typical tender is
a 30–60 page PDF. The eligibility rules are spread across a
general-conditions document, annexures and later corrigenda, and they are
written in a dozen ways: "average annual turnover of ₹1 Cr", "Rs. 1,00,00,000/-",
"40% of the estimated cost", "a valid ISO 9001 certificate".

A small business has no bid team to read all of that, and getting it wrong
is costly in both directions. A bid on a tender you're not eligible for
wastes the bid fee and the security deposit. Skipping one you could have won
is lost revenue.

TenderScout does the reading. People make the decisions, and they can check
every step against the page it came from.

## What it does

1. **Finds tenders.** A daily fetch reads GeM's public listing; tenders can also be added
   by PDF upload (private to your company), the main route for portals behind a CAPTCHA. Each morning
   every company gets its best new matches by Telegram and email.
2. **Reads the tender.** It extracts every eligibility requirement as typed data
   (amounts, years, certificate types) with the page and exact quote it
   came from. Corrigenda replace the clauses they amend.
3. **Checks the company.** Turnover, net worth, past projects and certificates are
   checked in code against the company profile. Each check comes out
   met / not met / missing document / unclear, with evidence.
4. **Recommends, then waits.** It gives a recommendation with its reasons, the risky
   clauses (penalties, unlimited liability) and the missing documents. Then the
   graph pauses for a person, who can ask questions about the tender (answered
   with citations) before deciding.
5. **After a "bid" decision:** draft cover letter and compliance statement,
   checked so they can't claim more than the profile supports, and a
   document checklist.

## Architecture

```mermaid
flowchart LR
    subgraph sources[Tender sources]
        gem[GeM public listing]
        upload[PDF upload]
    end

    subgraph backend[Backend: Docker Compose]
        api[FastAPI<br/>REST + SSE]
        worker[Celery worker<br/>ingestion + agents]
        beat[Celery beat<br/>daily schedule]
        tmcp[tender-mcp]
        cmcp[company-mcp]
        pg[(Postgres 16<br/>+ pgvector)]
        redis[(Redis<br/>queue + event streams)]
        minio[(MinIO<br/>PDFs)]
        tei[TEI embedder<br/>bge-m3]
    end

    web[Next.js web app] -->|REST, SSE| api
    upload --> api
    beat --> worker
    gem -->|fetchers| worker
    api -->|enqueue| redis --> worker
    api & worker --> minio
    worker -->|parse, OCR, chunk, embed| tei
    worker -->|agents call tools| tmcp & cmcp
    tmcp & cmcp --> pg
    worker -->|progress events| redis -->|SSE| api
    worker --> llm[LLM<br/>Gemini, Claude or Groq]
    worker --> notify[Telegram + email digest]
```

- **Ingestion:** PDF → PyMuPDF text and tables (Tesseract OCR only for pages
  with no text layer) → page-aware chunks → bge-m3 embeddings → pgvector.
- **Agents never touch the database.** They call two MCP servers: `tender-mcp`
  (search, get tender, get chunks, get corrigenda) and `company-mcp` (profile,
  documents, past projects, flag a missing document). Every tool call and LLM
  call is written to `audit_log` with latency, tokens and cost, and traced
  with OpenTelemetry: one trace per analysis step, nesting nodes, LLM calls
  and MCP calls across the worker and MCP containers.
- **The API doesn't run agents.** It records the request and queues it. The
  worker runs the graph and streams each step to the browser through Redis
  Streams and SSE.

## The bid-analysis graph

This diagram has the same nodes and edges as the compiled graph in
[agents/bid_graph.py](agents/bid_graph.py); `tests/test_readme.py` fails if
they drift apart.

```mermaid
flowchart TD
    __start__([START])
    __end__([END])
    __start__ --> load_tender
    load_tender --> extract_requirements
    extract_requirements --> validate_citations
    validate_citations --> reconcile_requirements
    reconcile_requirements --> financial_checker
    reconcile_requirements --> experience_checker
    reconcile_requirements --> certificate_checker
    reconcile_requirements --> risk_analyzer
    financial_checker --> aggregator
    experience_checker --> aggregator
    certificate_checker --> aggregator
    risk_analyzer --> aggregator
    aggregator --> human_decision
    human_decision -. question .-> qa_node
    qa_node --> human_decision
    human_decision -. bid .-> draft_documents
    human_decision -. bid .-> compliance_checklist
    human_decision -. no bid .-> __end__
    draft_documents --> __end__
    compliance_checklist --> __end__
```

- **extract_requirements** retrieves only the relevant passages, never the
  whole PDF, under a token budget with corrigenda included first. It returns
  structured output: each requirement has a kind, typed parameters, a page and
  a quote.
- **validate_citations** checks every quote against the stored text of its
  page. **reconcile_requirements** applies corrigenda, merges duplicates and
  links criteria that contradict each other.
- **The four checkers run in parallel** (a LangGraph fan-out); their results
  merge through a reducer, and the aggregator waits for all four. Only the
  experience checker asks the LLM anything ("is this past project similar
  work?"). Amounts, dates and certificate expiry are compared in Python.
- **human_decision** calls `interrupt()`. The state is saved by the Postgres
  checkpointer, and any worker can resume it days later with the person's
  decision or question.

The matching graph is simpler: `load_company → screen → rerank`. SQL filters
come first, then embedding similarity, then a single batched LLM call that
reranks the top 20 ([docs/matching.md](docs/matching.md)).

## Eval results

Full method and per-tender results: [evals/](evals/dataset/README.md) and
`evals/results/<run>/report.md`.

- **Dataset:** 40 synthetic tenders, each run against 3 synthetic companies
  (strong, medium and weak).
- **Core suite (30 tenders):** criteria in tables, annexures and scanned pages,
  corrigenda, contradictions, and amounts written in several styles.
- **Hard suite (10 tenders):** what real tenders do to a reader. Long documents
  with scattered criteria, noisy scans, alternative criteria ("A or B or C"),
  exemptions for small enterprises, and look-alike traps.
- **Expected verdicts:** computed by running the real checkers and scoring
  policy on the labels, never typed in by hand.
- **Perfect reader:** a fake LLM that answers every call from the labels. Its
  score is the ceiling set by everything except the model.

The hard suite found real gaps, Phase 10 fixed them, and the same suite
measured the gain. "Before" is the pipeline at prompt set `bid-v3`; "after"
is `bid-v4` (Phase 10).

| Hard suite (10 tenders x 3 companies) | Perfect reader: before | Perfect reader: after | Gemini 3.5 Flash-Lite: before | Gemini 3.5 Flash-Lite: after |
|---|---|---|---|---|
| Requirement extraction: precision / recall | 100% / 90% | 100% / 100% | 92% / 91% | 95% / 98% |
| Citations whose quote is on the cited page | 100% | 100% | 96% | 100% |
| Check status right | 96% | 100% | 93% | 97% |
| **Verdict accuracy** | **80%** | **100%** | **58%** (19 runs) | **93%** (30 runs) |
| Unsafe bids (said bid, answer was no bid) | 0 | 0 | 0 | 0 |
| Latency / LLM calls per analysis (mean) | n/a (fake) | n/a (fake) | 7.0 s / 2.6 | 7.7 s / 2.7 |

On the 19 hard analyses both Flash-Lite runs share, correct verdicts went
from 11 to 17. On the core suite, Flash-Lite already scored 99% (90 runs,
`bid-v3`) and the perfect reader 100%.

What changed, each found by a hard tender:
- **Noisy scans** (T32, T39): a model quotes a scanned clause cleanly, but
  OCR's text differs ("4.4" for "4.1"), so the exact citation check failed.
  Scanned pages now accept a ≥ 90% character match, as long as every amount
  matches exactly.
- **Either/or criteria** (T33): "3 works of 40% or 2 of 50% or 1 of 80%" was
  checked as three mandatory rules. Now the best-met option counts.
- **MSE exemptions** (T35): small enterprises with a Udyam registration are
  exempt from some criteria. Now recorded and applied.
- **Another party's criteria** (T34): the OEM's ₹500 crore turnover was
  compared with the bidder's. Now it goes to a person.
- **ISO standards** (T40): one "ISO" document type covered every standard,
  so an ISO 9001 certificate met an ISO 27001 requirement. Now the numbers
  must match.

The two remaining Flash-Lite misses are judgement calls, both on the safe
side or debatable: it judged a CCTV network project not "similar" to
networking work (T35), and asked for review where the answer was no bid
(T36).

Still running (Gemini free tier, $0; `make eval-schedule` resumes daily):
`bid-v4` on the core suite for Flash-Lite, and Gemini 3.5 Flash (all verdicts
right so far, but about 55 s and 5,000 output tokens per analysis).

What the numbers say:
- **The core suite no longer separates models;** the hard suite does.
- **Evaluate the system, not just the model.** Most of the hard-suite gap
  was in code around the model (citation checks, rules, document types), and
  the perfect reader showed it before any model was blamed.
- **No unsafe bids anywhere.** The scoring policy turns doubt (an unverified
  citation, a missing document, a contradiction) into "needs review", never
  into "bid".

Limits: the same author wrote the system and the dataset, and synthetic text
is cleaner than real tenders. Adding hand-labelled public tenders is the
next step.

## Running it

Requires Docker (Desktop, OrbStack or Colima) with **at least 8 GB of RAM**
for the local embedder, and [uv](https://docs.astral.sh/uv/). Set an LLM key
in `.env`: `GEMINI_API_KEY` for Gemini's free tier, or `ANTHROPIC_API_KEY`.

```bash
make up            # create .env, build and start the stack (first run downloads bge-m3, ~2.3 GB)
make migrate       # database migrations
make seed          # demo company + tenders, ingested with real OCR and embeddings
make create-user email=you@firm.in     # a login for the demo company (asks for the password)
make web           # web app on http://localhost:3000 (or: make web-docker); new companies sign up there

make analyze tender=DEMO-DESKTOPS-2026   # a bid analysis from the CLI, up to the decision
make match && make digest                # daily matching + digest (email lands in Mailpit)
make fetch source=gem                    # fetch GeM's public listing now (beat runs it daily)

make test          # 571 tests; no real LLM or portal is ever called
make lint          # ruff + mypy --strict
make eval fake=1   # the eval suite with the perfect-reader fake LLM (free, ~5 min)
make eval model=gemini-3.5-flash-lite    # the eval suite with a real model (resumable)
make tracing-up    # Phoenix trace viewer on http://localhost:6006 (set TRACING_* in .env first)
```

| Service | URL |
|---|---|
| Web app | http://localhost:3000 |
| API docs | http://localhost:8000/docs |
| Mailpit (dev email) | http://localhost:8025 |
| MinIO console | http://localhost:9001 |
| Phoenix (traces, optional) | http://localhost:6006 |
| tender-mcp / company-mcp | http://localhost:8101/mcp, http://localhost:8102/mcp |

The MCP servers also run over stdio for Claude Desktop or the MCP Inspector;
see [docs/mcp.md](docs/mcp.md). `make help` lists every target.

To run it on a server with HTTPS, see [docs/deploy.md](docs/deploy.md).

## Design decisions

The short version. The reasoning, with the measurements, is in
[docs/design-notes.md](docs/design-notes.md).

- **The LLM reads; code decides.** The LLM turns prose into typed requirements
  and judges whether past work is "similar". Every comparison of amounts,
  dates and certificate validity, and the final recommendation, is ordinary
  Python with explicit rules. That makes it testable, explainable, and the same
  every time.
- **Every claim is verified, not trusted.** A quote must appear on the page it
  cites, or it is flagged and blocks a "bid". Q&A answers follow the same
  rule. Drafts are checked so they can't state a registration number, amount
  or "we meet all criteria" that the data doesn't support.
- **Doubt resolves to "needs review", never to "bid".** For an MSME a wrong bid costs
  money and a wrong "needs review" costs ten minutes of reading.
- **A human decides, through a real pause.** LangGraph's `interrupt()` with a
  Postgres checkpointer. The analysis can wait for days, survive restarts, and be
  resumed by any worker. Redelivered tasks don't apply a decision twice.
- **Agents reach data only through MCP tools.** Two small servers with typed
  outputs and limits in their schemas: a tool can't return a whole document.
  Every call is audited.
- **Cheapest filter first in matching.** SQL, then embeddings, then one LLM
  call for the top 20. The savings against sending every tender to the LLM are
  measured on each run.
- **Retrieval, never the whole PDF.** Page-aware chunks, tables kept whole,
  hybrid search (semantic + keyword, Reciprocal Rank Fusion), and a token
  budget on what the LLM sees.
- **The LLM sits behind one interface.** It covers Gemini, Claude, Groq and a
  fake for tests. A fallback chain behind the same interface moves to the next
  model when one is rate-limited or down, and records which model answered. The model name and prompt version are stored with every analysis,
  and prompts are versioned with their output schemas: editing a shipped prompt
  fails a test.
- **Accounts with server-side sessions.** Passwords are argon2id hashes;
  session and reset tokens are random and stored only as SHA-256 hashes. The
  browser holds the token in an httpOnly, SameSite=Lax cookie and calls the
  API through the web app's own origin, so no token is ever in page
  JavaScript. Another company's data is a 404, the same as a missing id.
- **Polite, legal ingestion.** Public listing pages only. The fetcher obeys
  robots.txt, rate-limits itself, and stops at a login or CAPTCHA. Manual
  upload is a first-class path, not a fallback.
- **Uploads are private and checked.** A PDF you upload is visible only to
  your company. Before anything is embedded, a word-group check (no LLM)
  asks whether it looks like a tender at all. If not, it's set aside with the
  reason, and you can still choose "Analyse anyway". Owners can delete an
  upload with everything made from it, and uploads are capped at 20 per
  company per day.
- **Tracing is plain OpenTelemetry.** Spans carry both OpenInference and
  GenAI attributes, so Phoenix (local) or Langfuse is a setting, not a code
  change. The trace context crosses into the MCP servers in the request's
  `_meta`, so a tool's server-side span nests under the node that called it.
  Prompts are kept off spans unless you turn content capture on.
- **The evals measure the system, not just the model.** Expected verdicts come
  from the real policy, and a perfect-reader fake shows the ceiling. Core and
  hard suites are reported separately so an average can't hide the hard cases.

## Project layout

```
apps/api/          FastAPI: tenders, analyses (+ SSE), matching, companies
apps/worker/       Celery tasks and beat schedule
apps/web/          Next.js + Tailwind; API types generated from OpenAPI
agents/            bid_graph.py, matching_graph.py, nodes/, prompts/ (versioned),
                   citations.py, scoring.py, checkpoint.py, runner.py
mcp_servers/       tender_mcp/, company_mcp/, common/ (audit, transports)
ingestion/         fetchers/ (one module per portal), parsing/ (PyMuPDF, OCR, chunker)
core/              settings, LLM clients, embeddings, storage, queue, events
db/                SQLAlchemy models, Alembic migrations
notifications/     Telegram + email digest
evals/             dataset/ (40 tenders, 3 companies), oracle, metrics, runner, results/
docs/              design-notes.md, agents.md, mcp.md, matching.md
tests/             pytest; fixture PDFs in tests/fixtures/
```

## Future work

- **More portals:** CPPP and state NIC portals, from their public listing pages.
  Their PDFs sit behind CAPTCHAs, so those stay with manual upload.
- **A harder hard suite.** Both cheap models now pass most of it; the next
  set should come from real tenders' failure modes, not the author's.
- **Real tenders in the evals:** hand-labelled public tenders in the same
  label format, including Hindi and bilingual ones (bge-m3 and the OCR already
  handle Hindi).
- **Multiple companies per user**, and auth on the MCP servers (today they
  are reachable only inside the Docker network).
- **Download PDFs only for matched tenders**, not the first 20 in the listing.
