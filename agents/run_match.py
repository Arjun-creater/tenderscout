"""Matching from the command line: run it, report its cost, send digests.

    make match            # uv run python -m agents.run_match run [--company <uuid>]
    make match-report     # funnel + tokens + cost vs the no-filter baseline, per run
    make digest           # send pending digests (dev: Mailpit, http://localhost:8025)

`run` calls the configured LLM (free on the Gemini tier). Needs `make up`
and `make seed` (the demo company and 31 labelled listings).
"""

import argparse
import asyncio
import logging
import sys
import uuid
from decimal import Decimal

from sqlalchemy import select

from agents.match_cost import saved_fraction
from agents.match_runner import MatchOutcome, MatchSettings, run_matching
from core.config import get_settings
from core.embeddings import get_embedder
from core.llm import LLMError, get_llm
from core.tracing import setup_tracing
from db.models import Company, MatchRun
from db.session import get_sessionmaker
from ingestion.listing import ensure_listing_embeddings
from notifications.digest import build_channels, send_digests
from scripts.seed_demo import DEMO_GSTIN


def _usd(x: Decimal | None) -> str:
    return "n/a" if x is None else f"${x:.4f}"


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


async def _company(arg: str | None) -> uuid.UUID:
    async with get_sessionmaker()() as s:
        which = Company.id == uuid.UUID(arg) if arg else Company.gstin == DEMO_GSTIN
        cid = await s.scalar(select(Company.id).where(which))
    if cid is None:
        sys.exit("No such company (default: the demo company from `make seed`).")
    return cid


def _print_run(out: MatchOutcome) -> None:
    r = out.run
    print(f"\nRun {r.id}  status={r.status}  model={r.model_name}  {r.duration_ms} ms")
    print(
        f"Funnel: {r.open_tenders} open -> {r.after_filters} after SQL filters -> "
        f"{r.after_embedding} similar enough -> {r.reranked} sent to the LLM -> "
        f"{r.matched} matched"
    )
    used, base = r.tokens_in + r.tokens_out, r.baseline_tokens_in + r.baseline_tokens_out
    print(
        f"LLM: {r.llm_calls} call(s), {used:,} tokens (billed {_usd(r.cost_usd)}). "
        f"Without filters: ~{base:,} tokens. Saved {_pct(saved_fraction(used, base))}."
    )
    print(
        f"At {r.reference_model} list price: {_usd(r.reference_cost_usd)} "
        f"vs {_usd(r.baseline_reference_cost_usd)} without filters."
    )
    if r.error:
        print(f"Errors: {r.error}")
    print()
    for m in sorted(out.scored, key=lambda m: -(m.llm_score or -1)):
        score = "--" if m.llm_score is None else f"{m.llm_score:>3}"
        print(f"  [{score}] sim={m.embedding_score:.2f}  {m.title[:70]}")
        if m.reason:
            print(f"         {m.reason[:110]}")


async def cmd_run(company: str | None) -> int:
    s = get_settings()
    llm = get_llm()
    try:
        llm.ensure_ready()
    except LLMError as exc:
        print(exc, file=sys.stderr)
        return 1
    cid = await _company(company)
    sessions = get_sessionmaker()
    n = await ensure_listing_embeddings(sessions, get_embedder())
    if n:
        print(f"Embedded {n} new tender listings.")
    out = await run_matching(
        cid,
        llm=llm,
        sessions=sessions,
        tender_mcp=s.tender_mcp_url,
        company_mcp=s.company_mcp_url,
        settings=MatchSettings.from_settings(s),
    )
    _print_run(out)
    return 0


async def cmd_report() -> int:
    async with get_sessionmaker()() as s:
        runs = list(
            await s.scalars(
                select(MatchRun)
                .order_by(MatchRun.created_at.desc(), MatchRun.finished_at.desc().nulls_first())
                .limit(20)
            )
        )
    if not runs:
        print("No matching runs yet: `make match`.")
        return 0
    print(
        f"{'when':<17} {'status':<9} {'funnel (open>sql>emb>llm>match)':<32} {'tokens':>8} "
        f"{'baseline':>9} {'saved':>6} {'ref $':>9} {'base $':>9}"
    )
    used_total = base_total = 0
    for r in runs:
        used, base = r.tokens_in + r.tokens_out, r.baseline_tokens_in + r.baseline_tokens_out
        used_total, base_total = used_total + used, base_total + base
        funnel = f"{r.open_tenders}>{r.after_filters}>{r.after_embedding}>{r.reranked}>{r.matched}"
        print(
            f"{r.created_at:%Y-%m-%d %H:%M} {r.status:<9} {funnel:<32} {used:>8,} {base:>9,} "
            f"{_pct(saved_fraction(used, base)):>6} {_usd(r.reference_cost_usd):>9} "
            f"{_usd(r.baseline_reference_cost_usd):>9}"
        )
    print(
        f"\nLast {len(runs)} runs: {used_total:,} tokens vs ~{base_total:,} without filters "
        f"({_pct(saved_fraction(used_total, base_total))} saved)."
    )
    return 0


async def cmd_digest() -> int:
    s = get_settings()
    channels = build_channels(s)
    if not channels:
        print("No channel configured: set TELEGRAM_BOT_TOKEN and/or SMTP_HOST.", file=sys.stderr)
        return 1
    results = await send_digests(
        get_sessionmaker(),
        channels,
        min_score=s.digest_min_score,
        max_items=s.digest_max_items,
        app_url=s.app_base_url,
    )
    if not results:
        print("Nothing new to send.")
    for r in results:
        print(
            f"{r.company_id}: {r.items} match(es), {r.status}, via {r.delivered or '-'}"
            + (f", failed: {r.failed}" if r.failed else "")
        )
    return 0


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run matching for one company")
    run.add_argument("--company", help="company UUID (default: the demo company)")
    sub.add_parser("report", help="recent runs: funnel, tokens and cost vs baseline")
    sub.add_parser("digest", help="send pending digests")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    if args.cmd == "run":
        return await cmd_run(args.company)
    if args.cmd == "report":
        return await cmd_report()
    return await cmd_digest()


if __name__ == "__main__":
    setup_tracing("cli")
    sys.exit(asyncio.run(main()))
