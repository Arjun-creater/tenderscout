"""Run one real bid analysis from the command line (real LLM: costs money).

    make analyze tender=DEMO-DESKTOPS-2026
    uv run python -m agents.run_bid --tender DEMO-DESKTOPS-2026 [--company <uuid>]

Runs on the host, so the Anthropic SDK finds your `ant auth login` profile
(or ANTHROPIC_API_KEY from the environment). Needs `make up` (Postgres + the
two MCP services) and `make seed` for the demo data.

This is a developer tool: it looks up ids in the DB directly for
convenience. The analysis itself still reads data only through MCP.
"""

import argparse
import asyncio
import logging
import sys
import uuid

from sqlalchemy import select

from agents.checkpoint import postgres_checkpointer
from agents.runner import AnalysisOutcome, run_bid_analysis
from core.config import checkpoint_db_url, get_settings
from core.llm import LLMError, get_llm
from core.tracing import setup_tracing
from db.models import Company, Tender
from db.session import get_sessionmaker
from scripts.seed_demo import DEMO_GSTIN


async def _resolve(tender_ref: str, company: str | None) -> tuple[uuid.UUID, uuid.UUID]:
    async with get_sessionmaker()() as s:
        try:
            tid: uuid.UUID | None = uuid.UUID(tender_ref)
        except ValueError:
            tid = await s.scalar(select(Tender.id).where(Tender.source_ref == tender_ref))
        if tid is None:
            sys.exit(f"No tender {tender_ref!r}. Try `make seed`, or pass a tender UUID.")
        which = Company.id == uuid.UUID(company) if company else Company.gstin == DEMO_GSTIN
        cid = await s.scalar(select(Company.id).where(which))
        if cid is None:
            sys.exit("No such company (default: the demo company from `make seed`).")
    return tid, cid


def _print(out: AnalysisOutcome) -> None:
    a = out.assessment
    print(f"\n{a.summary}\nanalysis_id={out.analysis_id}  LLM cost ≈ ${a.llm_cost_usd:.4f}\n")
    results = {r.requirement_id: r for r in out.state.get("results", [])}
    for req in out.state.get("requirements", []):
        res = results.get(req.id)
        mark = "✓" if req.citation_verified else "✗ UNVERIFIED"
        if not req.active:
            print(f"{req.id} [replaced] {req.text}\n     → {req.superseded_reason}")
            continue
        print(f"{req.id} [{res.status if res else '-'}] {req.text}")
        print(f"     p.{req.source_page} {mark}: “{req.source_quote[:110]}”")
        if req.conflicts_with:
            print(f"     ⚠ contradicts {', '.join(req.conflicts_with)}")
        if res:
            print(f"     → {res.reason}")
    for k in out.state.get("risks", []):
        mark = "✓" if k.citation_verified else "✗ UNVERIFIED"
        print(f"{k.id} [{k.severity} risk] {k.clause} (p.{k.source_page} {mark})")
    if a.reasons:
        print("\nWhy:")
        for r in a.reasons:
            print(f"  - {r}")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--tender", required=True, help="source_ref (e.g. DEMO-DESKTOPS-2026) or UUID"
    )
    parser.add_argument("--company", help="company UUID (default: the demo company)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

    s = get_settings()
    llm = get_llm()
    try:
        # Before any DB write: a missing key shouldn't leave a 'failed' analysis behind.
        llm.ensure_ready()
    except LLMError as exc:
        print(exc, file=sys.stderr)
        return 1
    tender_id, company_id = await _resolve(args.tender, args.company)
    print(f"Analysing with {llm.model_name} via {s.tender_mcp_url} and {s.company_mcp_url} ...")
    try:
        # The Postgres checkpointer, so the paused run can be resumed later
        # through the API (POST /analyses/{id}/decision or /questions).
        async with postgres_checkpointer(checkpoint_db_url(s), s.checkpoint_schema) as saver:
            out = await run_bid_analysis(
                company_id=company_id,
                tender_id=tender_id,
                llm=llm,
                sessions=get_sessionmaker(),
                tender_mcp=s.tender_mcp_url,
                company_mcp=s.company_mcp_url,
                checkpointer=saver,
                extract_context_tokens=s.extract_context_tokens,
            )
    except LLMError as exc:
        print(f"LLM call failed: {exc}", file=sys.stderr)
        return 1
    _print(out)
    print(
        f"\nStatus: {out.status}. Decide or ask through the API, e.g.\n"
        f"  curl -X POST localhost:8000/analyses/{out.analysis_id}/questions "
        "-H 'content-type: application/json' -d '{\"question\": \"What is the EMD?\"}'"
    )
    return 0


if __name__ == "__main__":
    setup_tracing("cli")
    sys.exit(asyncio.run(main()))
