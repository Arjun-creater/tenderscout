# Bid-analysis agent (LangGraph)

Given a company and a tender, the graph extracts the tender's eligibility
requirements, checks each one against the company, flags risky clauses and
recommends **bid / no_bid / needs_review**. Every claim about the tender cites
a page and an exact quote, and every quote is checked against that page. The
recommendation is advice: the graph then **pauses for a person**, who can ask
questions about the tender and then decides; on "bid" it drafts the documents.

```
START → load_tender → extract_requirements → validate_citations → reconcile_requirements
      → ┌ financial_checker   ┐
        │ experience_checker  │  run in parallel
        │ certificate_checker │
        └ risk_analyzer       ┘
      → aggregator → human_decision   ← interrupt: waits for a person (days, if need be)
           question → qa_node → back to human_decision
           bid      → [draft_documents | compliance_checklist] → END
           no_bid   → END
```

| Node | Reads (via MCP) | LLM? | Writes to state |
|---|---|---|---|
| `load_tender` | `get_tender` | no | `tender` (fails if no document is parsed) |
| `extract_requirements` | `get_tender_chunks` (about 9 focused queries + corrigenda) | yes, `extract_requirements@v2`, high effort | `requirements` |
| `validate_citations` | `get_tender_chunks(pages=…)` | no | `requirements` with `citation_verified` |
| `reconcile_requirements` | none | **no**: rules in `agents/reconcile.py` | `requirements` with `superseded_by` / `conflicts_with` |
| `financial_checker` | `get_profile` | **no**: numbers are compared in code | `results` |
| `certificate_checker` | `list_documents(valid_on=deadline)`, `flag_missing_document` | **no** | `results` |
| `experience_checker` | `get_past_projects` (value/date/client filters) | yes, `experience_similarity@v1`, low effort, only for "is this similar work?" | `results` |
| `risk_analyzer` | `get_tender_chunks` | yes, `risk_analysis@v1` | `risks` (quotes verified) |
| `aggregator` | none | **no**: deterministic rules | `assessment`, plus manual `results` |
| `human_decision` | none | no | `interrupt()`; then `pending_question` or `decision` |
| `qa_node` | `get_tender_chunks` (the question + corrigenda) | yes, `qa@v1`, low effort | `qa` (appended; quotes verified) |
| `compliance_checklist` | none | **no** | `checklist` |
| `draft_documents` | `get_profile`, `get_tender_chunks` | yes, `draft_documents@v2` | `drafts` (facts and compliance claims checked in code) |

## LangGraph concepts used

- **State and reducers** (`agents/state.py`). The graph holds one typed
  state. A node returns only the keys it changed, and LangGraph merges them
  in. `results: Annotated[list[CheckResult], operator.add]` *appends*
  instead of overwriting. That's what lets four parallel branches all write
  results; without a reducer, two writes to one key in a step raise
  `InvalidUpdateError`.
- **Supersteps: fan-out and fan-in** (`agents/bid_graph.py`). Nodes whose
  inputs are ready run together in one step, concurrently.
  `reconcile_requirements` has edges to four nodes, so they run at once.
  `add_edge([four nodes], "aggregator")` waits for all four, so the
  aggregator runs once, with everything merged.
- **Runtime context** (`agents/context.py`). Clients (LLM, MCP tools, the
  audit sessions) are passed as `context=BidContext(...)` and reach nodes as
  `runtime.context`. They're not in state, because state is checkpointed and
  must be plain data. Tests swap in FakeLLM and in-memory MCP servers just by
  passing a different context.
- **Checkpointer** (`agents/checkpoint.py`). State is saved after every
  step under `thread_id = analysis.thread_id`. In production it's
  `AsyncPostgresSaver`, so a paused run survives restarts and can be resumed
  by any worker; tests use `InMemorySaver` (with the same strict serializer).
- **`interrupt()`** (`agents/nodes/decision.py`). Stops the run inside a node
  and saves it. `Command(resume=value)` on the same thread reruns that node
  from the top, and `interrupt()` then returns `value`. Because of the rerun,
  nothing with side effects goes before the `interrupt()` call.
- **`Command(goto=..., update=...)`**. A node that both updates state and
  picks the next node(s), instead of a conditional edge. `goto` with a list
  fans out (drafts and checklist run in parallel).

## Design decisions

- **The LLM reads; code decides.** Extraction turns text into typed
  parameters (`min_turnover_inr=4000000`). The checkers compare numbers and
  dates in Python, which is exact, free and testable. The LLM judges only
  what code can't: is a UPS installation "similar work" to supplying
  desktops? The final recommendation comes from rules (`agents/scoring.py`),
  not from asking a model for a verdict.
- **Never the whole PDF.** Extraction sees corrigenda (always, newest first,
  because they override) plus the top passages for each focused query,
  interleaved by rank, under `EXTRACT_CONTEXT_TOKENS` (default 12k). A test
  asserts the budget holds.
- **Refs, not ids.** The model cites passages as `C3` and projects as `P2`.
  We map them back to document and project UUIDs. A model can't invent a
  document id; an unknown ref simply fails citation validation.
- **Citation validator** (`agents/citations.py`). It fetches the cited page
  of the cited *document*: page 1 of a corrigendum isn't page 1 of the main
  tender. It slices multi-page chunks at `[page N]` markers, normalises both
  sides (case, whitespace, curly quotes and dashes, hyphenated line breaks,
  table pipes) and requires an exact match, with `...` allowed between parts
  in order. Fuzzy matching is deliberately not used, because "almost the same
  words" is what a fabricated quote looks like. A failed quote is
  **flagged, not dropped**, and it blocks a "bid".
- **Scoring.** Requirements are weighted mandatory 2 / optional 1, and
  scored met 1 / unclear 0.5 / missing_doc 0.5 / not_met 0. The rules are:
  - **no_bid:** a mandatory requirement is not met *and* its quote was
    verified. A not_met resting on an unverified quote only triggers review.
  - **needs_review:** any mandatory requirement is unclear or has a missing
    document, any quote is unverified, any risk is high severity, any node
    errored, or no requirements were found.
  - **bid:** otherwise.
- **Failures degrade instead of crashing.** If a checker's tool or LLM call
  fails, its requirements become `unclear` and the error is recorded, so the
  outcome is needs_review, not a crash. The other branches' work is kept.
  Only `load_tender` and `extract_requirements` failures stop the run; the
  `analyses` row then says `failed`, with the error.
- **Audit.** MCP calls are logged by the servers, using `_meta`
  {analysis_id, run_id, node}. LLM calls are logged by `BidContext.ask`:
  prompt version, model, tokens, cost and latency, with input sizes but not
  the text. `analyses` stores `model_name`, `prompt_version` (`bid-v3` now) and
  `thread_id`.
- **Prompt versioning** (`agents/prompts/`). One file per version, e.g.
  `extract_requirements_v1.py` holding the prompt *and* its output schema.
  `versions.lock.json` pins a fingerprint for each. Editing a shipped prompt
  in place fails a test: copy it to `_v2`, then run
  `uv run python -m agents.prompts --lock`.
- **LLM behind one interface** (`core/llm/`). `LLMClient.structured(prompt,
  variables, Schema)` returns a parsed Pydantic object plus a `Usage`
  record. `AnthropicLLM` uses structured outputs
  (`messages.parse(output_format=...)`), so the API enforces the schema. It
  also sets per-prompt `effort` and the server-side refusal fallback
  (`fallbacks="default"`). `FakeLLM` scripts answers for tests.
- **MCP client, not langchain-mcp-adapters.** Nodes call tools in fixed code;
  no LLM chooses tools here. A thin typed client (`agents/tools.py`) is
  simpler and deterministic.

## LLM providers

All LLM calls go through `core/llm.LLMClient`; `LLM_PROVIDER` picks the
implementation. Nodes, prompts and tests don't change with the provider.

| | `anthropic` (default) | `gemini` |
|---|---|---|
| Default model | `claude-opus-5-5` | `gemini-3.5-flash`, falling back to `gemini-3.5-flash-lite` when overloaded (the version that answered is logged per call) |
| Cost per analysis | about $0.16 (Opus), $0.004 (Haiku 5.5) | $0 on the free tier, within its daily quota |
| Structured output | `messages.parse(output_format=Model)` | `response_json_schema` + Pydantic validation |
| Data use | not used for training | **free tier: Google may use prompts to improve its products**. Public tender text and synthetic demo data only; real customers need a paid tier |
| Credentials | `ant auth login` or `ANTHROPIC_API_KEY` | `GEMINI_API_KEY` / `GOOGLE_API_KEY` |

Company financials never reach the LLM with either provider (they are
compared in code); only past-project titles go to the similarity prompt.

## Phase 5.1: contradictory tenders and overclaiming drafts

The Phase 5 real run found two faults. Both are now fixed in code, with the
prompts improved as well, so a model that ignores its instructions is still
caught.

**1. The tender contradicts itself.** An annexure asked for "3 orders of ₹40
lakh"; Section 2.2 asked for 2 of ₹20 lakh. The model noticed, but only in
free text, so scoring returned **no_bid**. The model also kept a ₹2 crore
turnover rule that a corrigendum had lowered to ₹40 lakh, and listed ISO
twice. The new `reconcile_requirements` node (`agents/reconcile.py`) gives
each requirement a *criterion key*: turnover, net worth, experience, or a
certificate type. Then, among requirements with the same key:
- **Corrigendum wins:** the originals get `superseded_by`. They are not
  checked, scored or put on the checklist, but stay visible. A corrigendum
  whose quote failed verification overrides nothing.
- **Duplicates:** the stricter copy is kept (mandatory, then verified).
- **Contradiction:** different values on **different pages or documents**
  with no corrigendum set `conflicts_with`. The same page is left alone,
  because "3 orders of 40%, or 2 of 50%, or 1 of 80%" is a list of
  alternatives, not a contradiction.
- **The model's labels:** `extract_requirements@v2` adds a `conflict_group`
  label, which is added on top. A clash is caught if the rules *or* the
  model see it.

Scoring: a contradiction gives **no_bid only if the company fails every
version**. If it fails only some, the result is **needs_review**, with one
reason naming both pages and suggesting a pre-bid query. The checklist shows
one "check manually" item per contradiction.

**2. A draft claimed full compliance.** The cover letter said "we meet the
eligible criteria" with two blockers open. `draft_documents@v2` is given the
list of unmet requirements, is told not to make general claims while any
exist, and must start each compliance-table row with the requirement id.
Code then checks each draft (`bid_docs.compliance_issues`):
- a general claim ("meet / fulfil / comply with ... eligibility criteria",
  unless negated) while any requirement is not met;
- a row `| R3 | ... Complies |` whose check result isn't `met`.

Problems go in `DraftDocument.compliance_issues`, next to
`unsupported_facts`, for the person to fix before signing.

**Live re-run (Gemini):** R2 and R3 were linked as a contradiction, and the
result was needs_review instead of no_bid. Turnover and ISO each appeared
once.

## Phase 5: the human decision

**Flow.** `POST /analyses` creates the row (`pending`) and enqueues the
`advance_analysis` Celery task. The worker runs the graph to the interrupt
and sets `awaiting_decision`. `POST /questions` or `POST /decision` is
accepted only in that state: it moves the row to `running` under a row lock
(so two clicks can't both resume the graph) and enqueues the task again with
the person's input.

**`agents/runner.py: advance()`** is the single entry point. It reads the
checkpoint to decide what to do:

| Checkpoint says | Input | Action |
|---|---|---|
| empty | none | start from `load_tender` |
| paused at the interrupt | question / decision | `Command(resume=input)` |
| unfinished, not paused (worker died) | any | continue from the last checkpoint (`input=None`) |
| input already applied (same question_id, or a decision exists) | redelivered | skip |

That makes Celery's at-least-once delivery safe: a redelivered task never
answers a question twice or drafts twice.

**SSE.** The worker publishes one event per finished node (counts only, no
tender text) to a Redis Stream per analysis; `qa_answer` carries the answer.
`GET /analyses/{id}/events` replays after `Last-Event-ID`, then follows live
events, and closes at `awaiting_decision`, `completed` or `failed`. If the
stream has expired (24 h), it sends the current status from Postgres instead.
FastAPI's `EventSourceResponse` sends keep-alive pings.

**Q&A rules, enforced in code.** Retrieval → `qa@v1` → every quote verified
on its page. The answer is shown only if the model found it *and* every
citation checks out; otherwise it is "Not found in tender." (the failed
citations are kept, marked, for transparency).

**Bid path.** `compliance_checklist` is pure code: every requirement's
status (blocker / action needed / check manually / ready), the deadline in
IST, EMD, and verified medium/high risks. `draft_documents` writes a cover
letter, compliance statement and the declarations the tender asks for, with
`[FILL: ...]` for anything unknown; code then lists any identifier or rupee
amount not found in the profile or tender text as `unsupported_facts`.

**Audit.** Every MCP and LLM call in the new nodes goes through the same
audited paths; the person's questions and decision are logged as
`human.question` / `human.decision` (sizes, not text).

## Running it

```bash
make test                                # FakeLLM; no key, no network
# Free: LLM_PROVIDER=gemini + GEMINI_API_KEY in .env. Or Claude:
brew install anthropics/tap/ant          # once; then:
ant auth login                           # or set ANTHROPIC_API_KEY in .env
make up && make migrate && make seed
make analyze tender=DEMO-DESKTOPS-2026   # real LLM: costs money (about $0.10-0.20 on Opus 5.5)
```

The CLI stops at the decision point and prints the analysis id; continue it
through the API (`/questions`, `/decision`), which the worker picks up from
the Postgres checkpoint.

Model: `LLM_MODEL` (default per provider, see above).
The demo tender is designed to need review:
- the ISO certificate expired before the deadline, so it's flagged as a
  missing document;
- a service-centre requirement can't be checked automatically;
- the termination clause is high risk.

The corrigendum lowers the turnover requirement to ₹40 lakh, which the
company's ₹53 lakh average meets.
