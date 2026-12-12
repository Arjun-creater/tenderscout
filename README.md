# TenderScout

AI bid-analysis for Indian MSMEs: find government tenders (GeM, CPPP, state
portals, or manual PDF upload), check a company's eligibility against every
rule in the tender, flag risky clauses, and recommend bid / no-bid with every
claim citing the tender page it came from. A human always makes the final call.

> Status: **Phase 6**: daily matching and digest. Every morning each company
> gets its best new tenders by Telegram and email. They are found by SQL filters,
> then embedding similarity, then one LLM rerank of the top 20 only. Each run
> records its LLM cost next to what it would have cost without the filters
> (demo: 41% saved on day one, 82% on day two).
> Phase 5 built the bid-analysis flow: parallel eligibility checks, a
> recommendation, then a **pause for a person**, who can ask cited questions
> before deciding. Next: the web frontend.

## Quick start

Requires Docker (Desktop, OrbStack or Colima) and [uv](https://docs.astral.sh/uv/).

```bash
make up          # creates .env from .env.example, builds + starts the stack
make migrate     # applies Alembic migrations
curl localhost:8000/health
make test        # unit + DB tests
make test-docker # same, inside the worker container (adds the real-Tesseract test)
make lint        # ruff + mypy --strict
make web         # the web app on http://localhost:3000 (Next.js; see apps/web/README.md)
                  # or `make web-docker` for the production build in a container

# Ingest a tender PDF
curl -F file=@tests/fixtures/text_tender.pdf localhost:8000/tenders/upload
curl localhost:8000/tenders/<tender_id>/documents/<document_id>   # parse status, chunk count

make fetch source=gem   # run the GeM fetcher now (beat also runs it daily, 06:30 IST)

# MCP servers (see docs/mcp.md for Claude Desktop / MCP Inspector setup)
make seed               # demo company + tenders, prints ids to try

# Bid analysis with a real LLM (see docs/agents.md). Gemini free tier or Claude.
make analyze tender=DEMO-DESKTOPS-2026     # CLI: runs to the decision point

# ...or through the API (the worker runs it; progress streams over SSE)
curl -X POST localhost:8000/analyses -H 'content-type: application/json' \
     -d '{"tender_id": "<id>", "company_id": "<id>"}'
curl -N localhost:8000/analyses/<analysis_id>/events
curl -X POST localhost:8000/analyses/<analysis_id>/questions \
     -H 'content-type: application/json' -d '{"question": "What is the warranty period?"}'
curl -X POST localhost:8000/analyses/<analysis_id>/decision \
     -H 'content-type: application/json' -d '{"decision": "bid", "decided_by": "Asha"}'
curl localhost:8000/analyses/<analysis_id>   # results, Q&A, checklist, drafts

# Daily matching + digest (see docs/matching.md). Beat runs these at 07:30 / 08:00 IST.
make match           # SQL filters -> embeddings -> LLM rerank of the top 20
make match-report    # funnel, tokens and cost saved per run
make digest          # send new matches; dev email lands in Mailpit (localhost:8025)
```

The web app's API (Phase 7, see http://localhost:8000/docs):
- `GET/PATCH /companies/{id}`: the profile and matching preferences.
- `GET/POST /companies/{id}/documents` (upload / replace) and `GET /companies/{id}/projects`.
- `GET /companies/{id}/dashboard`, `/activity` and `/analyses`.
- `GET /tenders?q=`, `GET /tenders/{id}`, and `GET /tenders/{id}/documents/{doc}/file#page=N`.

The first `make up` downloads the bge-m3 model (~2.3 GB) into a volume; the
worker waits for the embedder to be healthy. Give Docker **at least 8 GB of
RAM**: the CPU embedder holds ~5.5–6 GB (fp32 weights plus ONNX's memory
arena). It runs with `--max-batch-tokens 4096` because the default warm-up
was OOM-killed on an 8 GB VM.

| Service  | URL                         |
|----------|-----------------------------|
| API      | http://localhost:8000/docs  |
| MinIO UI | http://localhost:9001       |
| Embedder | http://localhost:8080 (TEI) |
| tender-mcp | http://localhost:8101/mcp (Streamable HTTP) |
| company-mcp | http://localhost:8102/mcp (Streamable HTTP) |
| Mailpit  | http://localhost:8025 (dev inbox for digest email) |
| Postgres | localhost:5432              |

Port taken? Set `POSTGRES_PORT=5433` (etc.) in `.env` and update `DATABASE_URL`.

## Layout

```
apps/api/        FastAPI app (main.py; routes/: tenders, analyses + SSE, matching, companies,
                 health; presenters.py: labels and headlines the web app shows)
apps/worker/     Celery app, tasks (ingest, fetch, advance_analysis, matching, digests), beat schedule
apps/web/        Next.js + Tailwind web app; API types generated from openapi.json
core/            settings, object storage, embeddings, task queue, event bus (each behind an interface)
db/              SQLAlchemy models, async session, Alembic migrations
ingestion/
  parsing/       PyMuPDF parsing, OCR, header/footer cleanup, page-aware chunker
  fetchers/      fetcher interface + registry, polite HTTP client, GeM, runner
  pipeline.py    parse → chunk → embed → tender_chunks for one document
  listing.py     one-line listing embeddings (tenders with no PDF yet)
mcp_servers/
  common/        injected deps, audit decorator, stdio/HTTP CLI
  tender_mcp/    search_tenders, get_tender, get_tender_chunks, get_corrigenda, screen_tenders
  company_mcp/   get_profile, list_documents, get_past_projects, flag_missing_document, get_match_history
core/llm/        LLMClient interface, AnthropicLLM, GeminiLLM, FakeLLM, price table
agents/
  bid_graph.py   the LangGraph graph; state.py (BidState, Requirement, CheckResult, Risk)
  nodes/         load/extract/validate, checkers, risk, aggregate, decision, qa, bid_docs
  prompts/       versioned prompts + output schemas, versions.lock.json
  citations.py   checks every quote is on its cited page
  scoring.py     deterministic score + bid / no_bid / needs_review
  checkpoint.py  Postgres checkpointer + strict serializer allowlist
  runner.py      advance(): start / resume / recover a run, save it, publish events; run_bid.py is the CLI
  matching_graph.py  load_company → screen → rerank; nodes/matching.py
  match_runner.py    one run: match_runs row, upsert matches; match_cost.py: baseline + savings; run_match.py is the CLI
notifications/   Telegram + email channels, digest formatting, send_digests
scripts/         seed_demo.py (also used by the MCP and agent tests), demo_listings.py (31 labelled listings)
docs/            mcp.md (transports, Claude Desktop), agents.md (bid graph), matching.md (matching + digest)
evals/           (later phase)
tests/           fixtures/ holds the PDFs + the script that generates them
```

## Schema

| Table | Purpose |
|---|---|
| `companies` | Bidder profile: GSTIN, Udyam, MSME category, per-FY turnover, sectors, profile embedding |
| `company_documents` | Certificates etc. in MinIO, with `valid_until` |
| `past_projects` | Track record used by the experience checker |
| `tenders` | One row per tender, unique on `(source, source_ref)` |
| `tender_documents` | PDFs (main, corrigendum, annexure, BoQ), deduplicated by sha256 |
| `tender_chunks` | Page-aware text chunks + `vector(1024)` embedding, HNSW index |
| `matches` | Matching-graph output, with the score from each funnel stage |
| `analyses` | Bid-analysis output (requirements, results, risks, score, reasons, missing docs) + model name, prompt version, LangGraph thread, human decision |
| `audit_log` | Every agent tool call: tool, input, output summary, latency, tokens, cost |
| `document_flags` | Documents a company is missing for a tender (raised by agents via `flag_missing_document`) |

## Ingestion

```
POST /tenders/upload ─┐                        Celery: ingest_document(doc_id)
                      ├─► MinIO ─► enqueue ─►  parse (PyMuPDF) ─► OCR pages with no text layer
fetch_tenders (beat) ─┘                        ─► tables → Markdown ─► strip headers/footers
                                               ─► page-aware chunks ─► embed (TEI/bge-m3)
                                               ─► tender_chunks (delete + insert, one txn)
```

### GeM fetcher

GeM's public **All Bids** page (no login, no CAPTCHA, allowed by its
robots.txt) loads bids from `/all-bids-data` using a CSRF token embedded in
the page. The fetcher makes the same two requests a browser makes. Bid PDFs
are public at `/showbidDocument/<id>`. Review GeM's terms of use before
running it on a schedule.

**PDFs on demand.** A daily fetch downloads at most 20 PDFs (a GeM listing
has thousands of bids). Every other tender records where its PDF lives, and
the API reports it as `pdf_status: "available"`. When someone analyses one,
the worker downloads and reads the PDF as the first step of the analysis
(`ingestion/on_demand.py`), shown live as "Download and read the tender PDF".
Only portals whose fetcher sets `public_documents = True` are downloaded from;
for portals behind a CAPTCHA (CPPP, state NIC portals) the person attaches
the PDF they downloaded, and nothing tries to get past the CAPTCHA.

`tests/fixtures/gem_all_bids.json` is **reconstructed, not recorded**. To
verify the field mapping, save a real response from your browser (DevTools →
Network → `all-bids-data` → Save response) over that file and run
`make test`.

## Design decisions

### Matching and digest (Phase 6)

Full notes, with measured numbers, are in [docs/matching.md](docs/matching.md). In short:
- **Cheapest filter first.** SQL removes what is closed, out of state, too big
  or already scored. Embeddings rank what is left. Only the top 20 reach the
  LLM, in **one batched call**.
- **Savings are measured, not claimed.** Each `match_runs` row stores the
  real tokens and cost, plus a baseline estimated from the same run's
  per-tender token cost scaled to every open tender. Both are priced at
  Claude Opus 5.5 list price, so free-tier runs still show the difference.
- **Incremental.** Tenders the LLM already scored for a company are skipped
  the next day, so day two costs only the new listings.
- **The similarity floor is only a junk filter.** bge-m3 gave unrelated
  tenders 0.45–0.50 and relevant ones 0.48–0.61. The ranges overlap, so the
  LLM, not a threshold, decides relevance.
- **The digest is a separate task.** Matching runs at 07:30 and sending at
  08:00. A failed send is retried without paying for the LLM again, and
  `notified_at` is set only after a channel delivers.

### Contradictions and overclaiming drafts (Phase 5.1)

Notes in [docs/agents.md](docs/agents.md#phase-51-contradictory-tenders-and-overclaiming-drafts).
- **Code reconciles what the LLM extracted.** A corrigendum replaces the
  originals it amends; duplicates are merged. Two pages stating the same
  criterion differently are linked as a contradiction. The tender then
  gets **no_bid only if the company fails every version**; otherwise it is
  needs_review, with a suggested pre-bid query.
- **Drafts can't overclaim unnoticed.** A general "we meet all criteria"
  while something is unmet, or a "Complies" row that contradicts its check
  result, is flagged on the draft.

### Human decision, Q&A and the API (Phase 5)

Full notes in [docs/agents.md](docs/agents.md#phase-5-the-human-decision). In short:
- **`interrupt()` + a Postgres checkpointer.** The graph pauses at
  `human_decision` and its state is saved in Postgres (own `langgraph`
  schema). Any worker can resume it, days later, with `Command(resume=...)`.
- **The worker runs graphs, not the API.** The API records the request
  (row lock: a second click gets 409) and enqueues it; progress goes to a
  **Redis Stream**, which the SSE endpoint replays from `Last-Event-ID`, so a
  reconnecting browser misses nothing.
- **Idempotent resumes.** A redelivered task continues from the last
  checkpoint and skips a question or decision that was already applied.
- **Q&A can't make things up.** Every quote in an answer is verified on its
  page; otherwise the answer is "Not found in tender."
- **Drafts are checked in code.** Every GSTIN / PAN / Udyam number and rupee
  amount must match the profile or tender text, or it is flagged. The
  checklist uses no LLM at all.
- **Strict checkpoint deserialisation:** only allowlisted state types can be
  loaded from the checkpoint table.

### Bid-analysis agent (Phase 4)

Full notes are in [docs/agents.md](docs/agents.md). In short:
- **The LLM reads; code decides.** Extraction outputs typed parameters, and
  turnover, dates and certificate validity are compared in Python. The LLM
  only judges "similar work". The recommendation comes from explicit rules,
  never from a model's verdict.
- **Four checkers run in parallel** (a LangGraph fan-out). They merge
  through an `operator.add` reducer on `results`, and the aggregator waits
  for all four.
- **Every quote is verified** against the stored text of its cited page and
  document. Unverified quotes are flagged and block a "bid".
- **Never the whole PDF.** The LLM sees retrieved passages under a token
  budget, with corrigenda always included first.
- **Prompts are versioned with their output schema** and fingerprinted;
  editing a shipped prompt fails a test.
- **Everything is audited:** MCP calls and LLM calls (model, tokens, cost),
  with prompt version and model stored on the analysis.
- **Tests use FakeLLM** with in-memory MCP servers on the seeded demo data.
  The Anthropic adapter is tested against a mock HTTP transport.

### MCP servers (Phase 3)

Full notes are in [docs/mcp.md](docs/mcp.md). In short:
- **stdio for Claude Desktop and the Inspector; Streamable HTTP for agents
  in Docker.** It's one codebase with a `--transport` flag.
- **Typed Pydantic outputs.** They become `outputSchema`, and money is a
  `Decimal` string.
- **Limits live in the input schema** (`top_k ≤ 20`). Whole-document reads
  are refused in code.
- **Every call is audited** through a decorator, with `run_id`, `node` and
  `analysis_id` taken from the request's `_meta`.
- **Hybrid search uses Reciprocal Rank Fusion** to combine semantic and
  keyword results.
- **`flag_missing_document` is idempotent in the database:** a partial
  unique index plus `ON CONFLICT DO NOTHING`.
- **DNS-rebinding protection is on**, and the HTTP ports are published on
  127.0.0.1 only, because there's no auth yet.

### Ingestion (Phase 2)

- **OCR only where needed.** A page goes to Tesseract only if it has under 25
  characters of extractable text and contains an image. OCR is slow and
  noisier than a real text layer, so digital pages never pay for it.
  `ocr_page_count` is stored, so downstream steps know how much to trust the
  extracted numbers.
- **Tables are their own chunks and are never split mid-row.** Eligibility
  criteria often live in tables, and half a table loses its meaning. Large
  tables are split by rows with the header repeated in each part. Text inside
  a table is excluded from the surrounding paragraphs, so nothing is duplicated.
- **Chunks prefer page boundaries, and a chunk that spans pages gets inline
  `[page N]` markers.** Citations need exact pages: "pages 3-4" isn't good
  enough for a human checking a claim.
- **Overlap is whole paragraphs when they fit, otherwise trailing sentences.**
  This keeps a clause that crosses a chunk boundary retrievable, without
  cutting words in half.
- **Headers and footers are removed before chunking.** Blocks at the top or bottom of a page that
  repeat on ≥60% of pages (digits ignored, so "Page 3 of 40" matches) would
  otherwise make every chunk look alike to the embedder.
- **Ingestion is idempotent.** Chunks are deleted and re-inserted in one
  transaction, so retries and re-ingests never duplicate them. The slow
  embedding call happens *before* that transaction, so it never holds locks.
- **Bad input and broken infrastructure are handled differently.** A corrupt
  PDF is marked `failed` with the reason and never retried. MinIO, Postgres or
  the embedder being down raises, and Celery retries with exponential backoff.
- **Celery tasks + asyncio.** Each task calls `asyncio.run()`, which makes a new
  event loop each time. asyncpg connections and httpx clients are tied to the
  loop that created them, so each task builds its own `NullPool` engine and
  HTTP client rather than reusing process-wide ones.
- **Embeddings run in a separate TEI service.** This keeps torch (~2 GB) out
  of the app image. Each chunk stores `embedding_model`, so a model change can
  re-embed only the stale rows.
- **Uploads are checked by content, not by name.** The PDF magic bytes are
  checked, there's a hard size cap, and the file is hashed with sha256. The
  same PDF uploaded twice returns the existing tender. Writes go object →
  row → enqueue, so the worker never sees a row without its file.
- **The fetcher interface is small: a fetcher only turns a portal's public
  listing into `TenderListing`s.** Storage, dedup (upsert on
  `(source, source_ref)`), downloads and scheduling are shared. Adding a portal
  is one module plus `@register_fetcher`.
- **There's one polite HTTP client for every portal.** It sends an honest
  User-Agent, obeys robots.txt (RFC 9309: 4xx = allow, 5xx = disallow), allows
  one request per 2 s per host, and retries only 429/5xx. It stops hard on
  401/403 or a CAPTCHA page and never works around access controls.
- **Document downloads are capped per run (20).** A daily GeM listing has
  thousands of bids, and downloading every PDF would be wasteful and
  impolite. Matching (Phase 6) works on the listing text alone, so a tender
  needs no PDF to be matched. Fetching PDFs only for matched tenders is a
  possible next step.
- **PyMuPDF is pinned to `<2`.** 2.x bundles layout-analysis extras
  (onnxruntime, ~300 MB) that we don't use, and they have no Intel-Mac wheel.

### Foundation (Phase 1)

- **Enums are VARCHAR + CHECK, not native Postgres ENUMs.** Adding a value
  (a new portal, a new document type) is an ordinary migration instead of
  `ALTER TYPE`.
- **Money is `Numeric(18,2)`, never float.** Eligibility checks compare
  amounts against thresholds, and float rounding could flip a result.
- **Turnover is stored per financial year (JSONB).** Tenders ask for things like "average annual
  turnover of the last 3 FYs ≥ ₹X", so a single number isn't enough.
- **Requirements, check results and risks are JSONB on `analyses`.** They're
  written and read as a unit, and their shape will change as prompts do.
  Pydantic schemas enforce `source_page`, `source_quote`, status and evidence.
- **`tender_chunks.tender_id` is denormalised.** Retrieval is always scoped
  to one tender, so this makes it a single indexed filter with no join.
- **Pages are 1-based**, enforced by a CHECK constraint, because they show up in
  citations that a human checks against a PDF viewer.
- **HNSW, not IVFFlat.** It has no training step, so it works on an empty table,
  and it gives better recall/latency.
- **Embedding dim 1024 (bge-m3)** is local, free and multilingual (Hindi +
  English). It's fixed in the schema, so changing it means a new migration.
- **`audit_log` uses a BIGINT identity PK and `ON DELETE SET NULL`.** It's append-only,
  and the audit history outlives the analysis it describes.
- **`/health` is a readiness check.** It probes DB, Redis and MinIO concurrently,
  each with its own timeout, and returns 503 when degraded. It reports only
  exception types, so it never leaks hostnames or credentials.
- **A test guards against migration drift.** `test_migration_matches_models`
  diffs the models against the migrated DB, so a model change without a
  migration fails CI.
- **MinIO comes from Chainguard's image (`cgr.dev/chainguard/minio`).** MinIO
  stopped publishing official Docker images in late 2025. The app only talks
  generic S3 through boto3, so the store can be swapped (RustFS, Garage, AWS S3)
  by changing `MINIO_IMAGE` / `S3_ENDPOINT_URL`, with no code changes.
- **DB tests use their own `tenderscout_test` database.** Each test runs inside a rolled-back
  transaction, and the tests skip cleanly when Postgres isn't running.
