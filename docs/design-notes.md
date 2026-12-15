# Design notes

The reasoning behind TenderScout's design, phase by phase, with the numbers
measured along the way. The [README](../README.md) has the short version.
Deeper notes per area: [agents.md](agents.md) (bid-analysis graph),
[mcp.md](mcp.md) (MCP servers), [matching.md](matching.md) (matching and digest),
[../evals/dataset/README.md](../evals/dataset/README.md) (eval dataset).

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

**Which bids.** Each run reads two sort orders, 15 pages each (up to 300
bids, about a minute of polite requests), and stores each bid once:
newest published first (`Bid-Start-Date-Latest`), then latest closing first
(`Bid-End-Date-Latest`). Run daily, the first pass catches every new bid on
its first day with its whole bidding window ahead; stored bids stay until
they close, so coverage builds up day by day instead of re-reading the same
far-off bids. The second fills in bids published before fetching started.
Reverse auctions (`GEM/yyyy/R/...`) are skipped: only the parent bid's
participants can join one. (Newest-first was dropped once because its pages
were mostly reverse auctions; with those skipped, the real bids left on
those pages are exactly the new ones we want.)
Not "closing soonest": those pages are bids closing within hours, which
matching skips anyway. GeM has no "bids only" type filter; every type option
mixes in reverse auctions.

**A failed page keeps what came before.** If GeM drops the connection on a
later listing page, the run stops paging but keeps the tenders and PDFs it
already has, and queues those PDFs for reading. Before, the whole task
failed, and PDFs already downloaded were never read ("Reading PDF…" forever).

`tests/fixtures/gem_all_bids.json` is **reconstructed, not recorded**. To
verify the field mapping, save a real response from your browser (DevTools →
Network → `all-bids-data` → Save response) over that file and run
`make test`.

## Design decisions

### Going live (Phase 13)

- **Production refuses dev settings.** With `APP_ENV=production` the API
  will not start while a dev default is still set (`change-me` passwords,
  `minioadmin`, a localhost or `http://` base URL, Mailpit), and it says
  which one. A missing secret should fail the deploy, not run the live site
  with a password that is in the repo.
- **One compose file per environment.** `docker-compose.prod.yml` is
  standalone, not an override: overrides *add* to lists like `ports` and
  `volumes`, so a dev port or the source mount could survive into
  production. Only Caddy (HTTPS, HSTS, a 60 MB body cap, unbuffered SSE) is
  published. Migrations run as a one-shot service before the app starts.
- **Abuse limits counted from the database.** Analyses (10) and questions
  (40) per company per rolling day, reset emails (3) per account per hour,
  sign-ups (30) per hour site-wide. Each counts the rows the action already
  leaves (analyses, audit log, password resets, users), so there is no extra
  store and the counts survive restarts. A throttled reset still answers
  202, so the form never reveals whether an account exists.
- **Users see plain errors.** A failed analysis used to show the raw
  exception (`LLMRateLimitError: ...`). Now it says what happened and what
  to do (rate limit: try in an hour; provider down: a few minutes; anything
  else: try again, then write to support). The exception stays in the log.
- **Tenders close.** A nightly job (00:05 IST) marks OPEN tenders past their
  deadline CLOSED, and the Tenders search hides past deadlines at once, so a
  bid that closed this afternoon isn't offered tonight. A closed tender
  re-listed with a later deadline (a corrigendum extension) reopens.
- **Security headers from Next.js:** clickjacking blocked (`frame-ancestors
  'none'`, `X-Frame-Options`), `nosniff`, a strict referrer policy, no camera,
  mic or location. A full script CSP needs per-request nonces for Next.js's
  inline scripts, so it waits. The API docs are off in production.

### No attachments on shared tenders (Phase 12d)

- **Why:** "Attach PDF" let anyone add a file to a fetched GeM tender. That
  tender is shared, so the file would be read by every company's analyses.
  The tender check (12c) stops a resume, but not the *wrong* tender's PDF.
- **Now:** `POST /tenders/{id}/documents` accepts files only on your own
  uploaded tender (a corrigendum, annexure or BoQ for it); a shared tender
  answers 403. The button is gone. Where a tender has no readable PDF, the
  page says why and points to "Upload tender PDF", which makes a private
  copy only your company sees.
- **Little is lost:** GeM serves its PDFs publicly, so the worker downloads
  them itself when a tender is analysed. Only tenders with no document link
  (or a portal behind a CAPTCHA) need an upload. No user attachments on
  shared tenders existed when this shipped, so nothing had to be removed.

### Private uploads, the tender check, delete (Phase 12c)

- **Why:** with accounts, anyone could upload any PDF, and every upload was
  visible to every company. A resume was uploaded, embedded and analysed,
  and other accounts could see it.
- **Uploads are private.** `tenders.owner_company_id` (migration 0009) is set
  on upload; NULL means a fetched, public notice. One rule, `visible_tenders()`
  in apps/api/auth.py, is applied by every tender route and when an analysis
  starts. Someone else's upload is a 404, never a 403, so ids can't be probed.
  The upload key is `{sha256}:{company}`: re-uploading your own file is still
  a duplicate, and another company gets its own private copy.
- **MCP search and matching see public tenders only.** tender-mcp has no idea
  who is asking, so it never lists an upload; the owner analyses it directly.
  `get_tender` by id still works, because the API has checked ownership first.
- **"Does this look like a tender?"** (ingestion/tender_check.py) runs after
  the text is read and before anything is embedded, so a stray PDF costs no
  embedding or LLM call. Words are grouped by what they show (a notice to
  bidders, EMD / bid security, eligibility, submission dates, procurement
  terms, plus amendment / item schedule for follow-up documents). It counts
  groups, not words: a main document needs the notice plus 3 groups, and a
  corrigendum, annexure or BoQ needs 2. Hindi terms count too.
  All 50 eval PDFs and 4 fixtures pass (with OCR); the uploaded resume
  matched nothing. No LLM is used, so it's free, instant and reproducible.
- **The person has the last word.** A failed check marks the document
  `rejected` (a new parse status) with the reason. The uploader can choose
  "Analyse anyway", which sets `skip_tender_check` and re-reads the PDF; that
  choice is audited. Only uploads are checked: a PDF served by the portal
  itself is the official copy.
- **Delete** (owner only) removes the tender with its PDFs, chunks,
  embeddings, analyses, matches and flags. A SQL `DELETE` lets the
  `ON DELETE CASCADE` keys do the work (the ORM would try to null them).
  Files are removed after the commit: at worst an orphan file, never a row
  pointing at a missing one. LangGraph checkpoints live in their own schema
  and hold the analysed text, so a worker task (`forget_threads`) deletes
  those threads. `audit_log` keeps its rows (analysis link set to NULL): it's
  the record of what the agents did, and it stores summaries, not the
  document. A single rejected or unreadable attachment can be removed on its
  own; a parsed one may be cited by analyses, so it can't.
- **20 uploads per company per rolling 24 hours** (`MAX_UPLOADS_PER_DAY`),
  counted from `tender_documents.uploaded_by_company_id`, so there's no extra
  table. OCR and embedding are the expensive part, and this bounds them.
  Re-uploading a file you already have isn't counted.
- **Existing data:** tenders uploaded before 0009 have no owner, so they stay
  public. The migration can't tell who uploaded them.

### Editable business details (Phase 12b)

- **Why:** identity numbers, MSME category, state, net worth and turnover
  were read-only (meant for an admin), and only `make seed` filled them. With
  self-signup nobody could, so turnover rules all came out "check manually"
  and MSE waivers never applied.
- **Declared, then proven.** The person types what they declare; the
  checkers still want the evidence: a CA certificate or balance sheet for
  turnover, a valid Udyam certificate for a waiver. Typing a number doesn't
  make it proof.
- **Validation, the same in the API and the form:** GSTIN, PAN and Udyam
  formats; the PAN must equal characters 3 to 12 of the GSTIN; financial
  years like 2024-25 (April-March), each once; a state from the 36 states
  and UTs (apps/api/india.py and apps/web/src/lib/india.ts, kept equal by a
  test). A GSTIN already on another company is a 409.
- **Audit:** each change writes a `profile.update` row with
  `{field: {from, to}}`, the user, and identity numbers masked. The dashboard's
  activity feed shows "Company profile updated: turnover, GSTIN".
- **Turnover** keeps its stored shape (`{"2024-25": "6100000.00"}`), so the
  checkers and company-mcp read it unchanged; a PATCH replaces all years.

### Accounts: log in, sign up, password reset (Phase 12a)

- **Before:** no accounts; the web app showed the first company to anyone.
- **Tables** (migration 0008): `users` (one company each), `user_sessions`,
  `password_resets`. Rules in apps/api/accounts.py, HTTP in
  apps/api/routes/auth.py, the "who is asking" dependency in apps/api/auth.py.
- **Passwords: argon2id** (argon2-cffi defaults): slow and memory-hard, so a
  stolen hash is costly to guess; old hashes are upgraded at the next login.
- **Server-side sessions, not JWTs.** A token is 32 random bytes; the database
  keeps SHA-256(token). Logout deletes the row and takes effect at once; a
  password reset deletes every session ("log out everywhere"). A JWT can't be
  revoked before it expires without a blocklist, which is a session table anyway.
- **No account enumeration.** Login gives one message for a wrong email or a
  wrong password, and an unknown email still runs an argon2 verify so the
  timing matches. Reset always answers 202 and sends the email after the
  response. (Signup does say "already exists": unavoidable without email
  verification.)
- **Lockout:** 10 wrong passwords in a row lock the account for 15 minutes.
  Per-account, in the database; a per-IP limiter (Redis) is future work.
- **Cookie and same origin.** The web app's Server Actions put the token in
  an httpOnly, SameSite=Lax cookie. Browser calls go to `/api/*` on the web
  origin, which next.config.ts rewrites to FastAPI, so the cookie goes with
  them (SSE included, checked: events stream through unbuffered). Server
  Components forward the token as a Bearer header. httpOnly keeps it from
  XSS; Lax stops other sites sending it with a POST (CSRF).
- **Route guard:** `src/proxy.ts` (Next.js 16's name for middleware) only
  checks that the cookie exists and redirects to /login with `?next=`. It
  never calls the API; the API checks every request, and a stale cookie is
  sent to /login by `currentUser()`. `safeNext` rejects `//host` and
  absolute URLs (no open redirect).
- **Ownership:** `OwnCompany` / `OwnAnalysis` dependencies. Another company's
  id is a 404, not a 403, so ids can't be probed. Tenders are public notices:
  any logged-in user can list them.
- **Password reset** reuses the digest's SMTP sender (Mailpit in dev). The
  link works once, for 30 minutes. The reset link is never logged.
- **Existing data:** `make create-user` attaches a login to an existing
  company; the password is typed at a prompt, never in code or `.env`.
- Not built yet: email verification at signup, mobile OTP login, per-IP rate
  limits, several users per company, Terms/Privacy pages.

### Model fallback chain and Groq (Phase 11a)

- **Why.** On Gemini's free tier, a spent quota stopped every analysis with
  a rate-limit error. Quotas are per model and per provider, so another model
  can usually answer.
- **`FallbackLLM`** (core/llm/fallback.py) is itself an `LLMClient`, so no
  node changes. It tries the models in `LLM_FALLBACKS` in order:
  - a rate limit (`LLMRateLimitError`) rests that model for the wait the
    provider gave (a Gemini per-day quota: an hour), else 60 s, and moves on;
  - overloaded, down or "request too large" (`LLMUnavailableError`) moves on
    with no rest;
  - any other error (bad JSON, refusal, truncation) is raised: it is about the
    prompt, and a fallback would hide it.
- **Rests are process-wide.** `get_llm()` builds a chain per task; the rest
  table is shared, so the next task skips a spent model without calling it.
- **Which model answered** is in each call's `Usage.model` and
  `fallback_used`, so audit_log and the trace show it. The analysis keeps
  the configured (first) model's name.
- **Evals pin one model** (`get_llm(fallbacks=False)`): a score that mixes
  two models measures neither.
- **Groq client** (core/llm/groq_client.py): the OpenAI-compatible API over
  httpx, no SDK. Structured output via `json_schema` with `strict` off
  (strict mode forbids optional fields), validated with the Pydantic model
  as for Gemini. Short 429 waits (≤ 20 s) are waited out; longer ones go to
  the chain.
- **Limit measured on 2026-12-13:** Groq's free chat models (gpt-oss-120b,
  gpt-oss-20b, qwen3.8-27b) allow 8K tokens a minute. A full extraction
  (up to ~13K tokens) is refused with 413, which the chain treats as "try
  the next model". So Groq covers the checkers, rerank and Q&A, and Gemini
  flash-lite is the extraction fallback.
- **Free tiers are for public tender text and synthetic data only**, as with
  Gemini.

### ISO standards and measuring the gain (Phase 10c)

- **One "iso" document type was too coarse.** A real model merged "ISO 9001
  and ISO/IEC 27001" into one requirement, and the company's 9001 certificate
  met it. Splitting it wouldn't have helped: both halves would be "iso". So
  the certificate check now reads the standard numbers from the requirement
  and from the certificate titles: all of them must be held, a certificate
  that names no standard means "unclear" (a person looks), and a tender that
  names no standard accepts any valid ISO certificate, as before.
- **Before/after on the same suite.** Results folders are named by model and
  prompt set (`gemini-3.5-flash-lite-bid-v4`, `perfect-reader-bid-v4`), so
  each Phase 10 change is measured against the run before it instead of
  overwriting it.

### Citations on scanned pages (Phase 10b)

- **Exact matching stays the rule; OCR pages get a narrow exception.** A
  model reading a scanned clause tends to quote it cleanly (OCR's "4.4"
  quoted as "4.1"), so an exact check fails on a clause that is really
  there and the analysis falls back to "needs review".
- **Character-level similarity, ≥ 90%, per quote part** (rapidfuzz
  `partial_ratio`). It forgives OCR's character noise but not a paraphrase,
  which changes words, not characters.
- **Every number of 4+ digits must be on the page exactly.** Similarity
  alone accepts "Rs. 3,00,00,000" for "Rs. 30,00,000" (98%); a wrong amount
  is the one mistake a citation check exists to catch. Digit separators are
  ignored, since OCR reads "30,00,000" as "30.00,000".
- **Only where the page was OCR'd** (`is_ocr` on the chunk). Digital pages
  are still exact only.
- **Recorded, and shown, as a weaker kind of verified:** `citation_match =
  "ocr_fuzzy"` with the similarity; the web app says "scanned page, 96%
  match" next to the page link.
- **The perfect reader locates clauses the same way** and quotes the clean
  label text, as a model does, so the product's check decides.

### Either/or criteria, MSE exemptions, other parties' criteria (Phase 10a)

Found by the hard eval suite: each made a qualified company look "no bid".
- **Extraction v3 records them as data.** `alternative_group` labels the
  options of one either/or criterion; `waived_for` lists the enterprise
  categories exempt from a criterion; criteria about another party (an OEM's
  turnover) become "other", with no bidder thresholds, so they go to a person
  instead of being compared with the bidder's own turnover.
- **One rules module, used by the product and the eval oracle**
  (`agents/criteria.py`). Before, the oracle had its own copy of these rules,
  so the eval would have checked the labels against a policy the product
  didn't have.
- **A waiver needs the Udyam certificate, not just the category.** Being
  "micro" in the profile is a claim; the buyer will ask for the registration.
- **Alternatives reuse "superseded".** The options the company doesn't need
  are set aside with `superseded_by` = the best option, like a corrigendum's
  replaced criterion, so scoring and the checklist needed no new case. Best =
  met, then missing document (fixable), then unclear, then not met; ties go to
  a verified quote. It runs in the aggregator, which has every checker's
  results; each checker also resolves locally so a set-aside option doesn't
  flag missing documents.
- **Reconcile never links options of one group as a contradiction,** even
  on different pages.
- **For the extraction metrics, a set-aside option still counts as
  extracted:** it was read correctly; the company is just judged on another.

### Tracing (Phase 9a)

- **OpenTelemetry, not a vendor SDK.** `core/tracing.py` emits standard spans
  over OTLP/HTTP. Local Phoenix (`make tracing-up`) and Langfuse Cloud differ
  only in `TRACING_ENDPOINT` / `TRACING_HEADERS`. Unset, the tracer is
  OpenTelemetry's no-op, so tracing costs nothing when it's off.
- **Spans where the audit rows are written.** One root span per `advance()`
  step (start, each question, the decision), one per graph node (a wrapper
  added when the graph is built, `agents/traced.py`), one per LLM call in
  `BidContext.ask`, one per MCP call on each side. audit_log and the trace
  come from the same places, so they can't disagree.
- **`session.id` = the analysis id.** An analysis can pause for days at the
  human decision; each resume is a new trace, and Phoenix groups them into one
  session.
- **Context propagation through MCP `_meta`.** The client injects the W3C
  `traceparent` into the request's metadata and the server's audit decorator
  continues that trace. The MCP SDK's own spans (`tools/call`) join the same
  tree. A test checks the nesting across the in-memory transport.
- **An interrupt is not an error.** `interrupt()` raises `GraphInterrupt` to
  pause the graph; the node wrapper marks the span `langgraph.interrupted`
  instead of failed.
- **Content is opt-in.** Prompt variables and outputs hold company data, so
  they are on spans only with `TRACING_CAPTURE_CONTENT=true`, meant for a
  local collector. Token counts, model, prompt version and cost are always
  recorded.
- **Celery: set up after the fork.** The batch exporter runs a background
  thread, which doesn't survive `fork()`, so each pool process starts its
  own in `worker_process_init`.
- **Phoenix runs without auth** (on by default since Phoenix 23) because its
  port is published on 127.0.0.1 only, like Mailpit. With auth on, a system
  API key goes in `TRACING_HEADERS`.

### Evals (Phase 8)

- **Expected verdicts are computed, not typed.** `evals/oracle.py` runs the
  real deterministic checkers and scoring policy on the labels, standing in
  only for the LLM steps. A wrong verdict in a run is then an error in reading
  or judging, never a disagreement about policy; if the policy changes, a test
  fails until the dataset is regenerated.
- **A perfect-reader fake LLM measures the ceiling.** It answers every LLM call
  from the labels, so whatever it gets wrong is lost in retrieval, OCR,
  citation checking or the checkers, not in the model. On the core set it
  scores 100%; on the hard set 80%, which is how the gaps below were found.
- **Rule-based matching of extracted to labelled requirements**, not an LLM
  judge: pair by kind (turnover, net worth, experience, certificate type),
  then by matching numbers, then by word overlap. Deterministic and free, and
  a judge's mistakes can't leak into the score.
- **Core and hard suites are reported separately.** The first cheap model
  matched the perfect reader on the core 30, so the averages would have hidden
  every interesting failure.
- **Runs are resumable** (`runs.jsonl`, one line per analysis) and stop
  cleanly on a rate limit, so a free-tier quota can finish a run over several
  days; `make eval-schedule` resumes it daily.
- **Unsafe bids are counted on their own.** Saying "bid" where the answer is
  "no bid" costs an MSME a bid fee and a possible blacklisting; saying
  "needs review" costs a person ten minutes. The policy is tuned so the first
  stays at zero.

### Matching and digest (Phase 6)

Full notes, with measured numbers, are in [docs/matching.md](matching.md). In short:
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
- **The digest is a separate task.** Matching runs at 12:45 and sending at
  13:15. A failed send is retried without paying for the LLM again, and
  `notified_at` is set only after a channel delivers.

### Contradictions and overclaiming drafts (Phase 5.1)

Notes in [docs/agents.md](agents.md#phase-51-contradictory-tenders-and-overclaiming-drafts).
- **Code reconciles what the LLM extracted.** A corrigendum replaces the
  originals it amends; duplicates are merged. Two pages stating the same
  criterion differently are linked as a contradiction. The tender then
  gets **no_bid only if the company fails every version**; otherwise it is
  needs_review, with a suggested pre-bid query.
- **Drafts can't overclaim unnoticed.** A general "we meet all criteria"
  while something is unmet, or a "Complies" row that contradicts its check
  result, is flagged on the draft.

### Human decision, Q&A and the API (Phase 5)

Full notes in [docs/agents.md](agents.md#phase-5-the-human-decision). In short:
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

Full notes are in [docs/agents.md](agents.md). In short:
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

Full notes are in [docs/mcp.md](mcp.md). In short:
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
- **The same model can also come from Cloudflare (`EMBEDDINGS=cloudflare`).**
  The TEI container is ~3 GB of a ~4.5 GB stack, so it alone decides the
  server size. Workers AI hosts the same bge-m3, so vectors from either
  source share one space, keep the same `embedding_model` name and can be
  mixed; both are stored as unit vectors (we normalise Cloudflare's, TEI is
  asked to). Local stays the default because it keeps tender and profile text
  on our server; Cloudflare trades that for running on a 2-4 GB machine.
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
- **Demo mode is one shared account, guarded by the API, not a fake UI.**
  "Try the demo" (`POST /auth/demo`) gives visitors a real session for the
  account in `DEMO_EMAIL`, so they see the real product. Safety lives in the
  API: requests carry `Principal.is_demo`, and the routes that would let one
  visitor spoil it for the next refuse (`refuse_in_demo`: profile edits,
  manual matching runs, changing a pinned example, password reset) or get
  tighter limits (`daily_limit`). Visitors' uploads and analyses are deleted
  by an hourly job once a day old, not by a nightly reset: the live demo runs
  on a computer that may sleep at night, and Celery beat doesn't catch up on
  missed runs. Pinned analyses (`analyses.pinned`) are the examples every
  visitor can open without spending the shared LLM quota.
