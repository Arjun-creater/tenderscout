# TenderScout — project brief

## What we're building
TenderScout is an AI bid-analysis platform for Indian small businesses (MSMEs).
It finds government tenders (GeM, CPPP, state portals, or manual PDF upload),
checks a company's eligibility against every rule in the tender, flags risky
clauses, and gives a bid / no-bid recommendation where every claim cites the
tender page it came from. A human always makes the final decision.

This is a portfolio project for backend, forward-deployed engineer, AI engineer
and GenAI engineer roles, so code quality, tests, observability and a clear
README matter as much as features.

## Tech stack
- Python 3.12, uv for dependency management
- FastAPI + Pydantic v2, SQLAlchemy 2 (async) + Alembic
- Postgres 16 + pgvector, Redis
- Celery (worker + beat) for ingestion and scheduled jobs
- MinIO (S3-compatible) for PDF storage
- PyMuPDF for PDF text/tables; Tesseract OCR only for pages with no text layer
- LangGraph for agents, with Postgres checkpointing
- Official MCP Python SDK v2 (`MCPServer`, formerly FastMCP) for our own MCP servers
- LLM access behind one interface (`app/llm/client.py`) so the provider can be swapped;
  a fake LLM client for tests
- Langfuse or LangSmith for tracing
- Frontend: Next.js + Tailwind (built last)
- Docker Compose for everything; pytest + pytest-asyncio for tests; ruff + mypy

## Architecture
1. Ingestion: fetchers (one module per portal) + manual upload → store PDF in MinIO
   → parse (PyMuPDF, OCR fallback) → chunk with page numbers → embed → pgvector.
2. MCP servers (agents never touch the DB directly):
   - `tender-mcp`: search_tenders, get_tender, get_tender_chunks, get_corrigenda
   - `company-mcp`: get_profile, list_documents, get_past_projects, flag_missing_document
3. Agents (LangGraph):
   - Matching graph (daily): SQL quick filter → embedding match → LLM rerank of top 20 only → notify
   - Bid-analysis graph: load_tender → extract_requirements (structured output)
     → parallel [financial_checker, experience_checker, certificate_checker, risk_analyzer]
     → aggregator → INTERRUPT for human decision (bid / no_bid / question)
     → bid: draft_documents + compliance_checklist; question: qa_node → back to interrupt
4. API: FastAPI REST + SSE for streaming agent progress.
5. Notifications: Telegram bot + email daily digest.

## Core data rules
- Every extracted Requirement stores `source_page` and `source_quote`.
- Every CheckResult has status: met | not_met | missing_doc | unclear, plus evidence.
- Never send a whole tender PDF to the LLM — retrieve relevant chunks first.
- Log every agent tool call to `audit_log` (tool, input, output summary, latency, cost).
- Store prompt version and model name with every analysis.

## Folder structure
tenderscout/
  apps/api/  apps/worker/  apps/web/
  agents/ (matching_graph.py, bid_graph.py, nodes/, prompts/, state.py)
  mcp_servers/tender_mcp/  mcp_servers/company_mcp/
  ingestion/fetchers/  ingestion/parsing/
  db/ (models, migrations)
  evals/ (dataset/, run_evals.py)
  tests/
  docker-compose.yml  README.md

## How to work with me
- Work one phase at a time. Before writing code, show a short plan and wait for my OK.
- Small, focused changes. After each step, tell me how to run and test it.
- Write tests alongside code. Tests must not call real LLMs or real portals —
  use the fake LLM client and fixture PDFs in `tests/fixtures/`.
- Never hardcode secrets; use `.env` (commit only `.env.example`).
- Do not scrape behind logins or bypass CAPTCHAs. Use public listing pages only,
  respect each portal's terms, and treat manual PDF upload as a first-class path.
- Explain non-obvious design decisions briefly in code comments or the README —
  I need to explain them in interviews.
- I'm learning: when you use a LangGraph or MCP concept for the first time,
  explain it in 2–3 lines.