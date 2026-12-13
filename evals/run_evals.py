"""Run the eval: every tender x company through the real bid graph, then score.

    make eval                         real LLM (LLM_PROVIDER in .env); resumable
    make eval fake=1                  the perfect-reader fake: free harness check
    make eval limit=3                 the first 3 tenders only (a smoke run)
    make eval tenders=T05,T07 companies=medium
    make eval-report                  rewrite report.md from the saved runs

Runs inside the worker container (`make eval` does that), which has
Tesseract for the scanned pages and reaches Postgres and the embedder by
service name.

Resumable: each finished analysis is appended to
evals/results/<run>/runs.jsonl at once, and a re-run skips what's there. If
the provider's quota runs out (Gemini's free tier has daily limits), the run
stops cleanly; the same command later carries on. The report is rewritten
from runs.jsonl after every run, so it always reflects what's done.
"""

import argparse
import asyncio
import json
import logging
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agents.prompts import PROMPT_SET
from core.config import get_settings
from core.embeddings import get_embedder
from core.llm import LLMClient, LLMError, get_llm
from core.storage import InMemoryObjectStore
from core.tracing import setup_tracing
from evals import report
from evals.fake import perfect_reader
from evals.harness import (
    RateLimitedError,
    ensure_database,
    eval_db_url,
    eval_deps,
    load_tender,
    run_one,
    seed_companies,
)
from evals.metrics import score_run, summarize
from evals.schema import COMPANY_KEYS, CompanyKey, load_companies, load_tenders
from ingestion.parsing.ocr import OcrEngine

RESULTS = Path(__file__).parent / "results"
log = logging.getLogger("evals")


def migrate(url: str, reset: bool) -> None:
    """Bring the eval DB to the latest schema (sync: Alembic runs its own event loop)."""
    cfg = Config("alembic.ini")
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={url}"]})()  # = `alembic -x url=...`
    if reset:
        command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


def run_name(llm: LLMClient) -> str:
    return re.sub(r"[^a-zA-Z0-9.-]+", "-", f"{llm.model_name}-{PROMPT_SET}")


def read_runs(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write_report(run_dir: Path, meta: dict[str, Any]) -> str:
    tenders = {t.id: t for t in load_tenders()}
    companies = load_companies()
    records = read_runs(run_dir / "runs.jsonl")
    today = date.today()
    scores = [score_run(r, tenders[r["tender"]], companies[r["company"]], today) for r in records]
    columns = [("All", summarize(scores))]
    for suite in ("core", "hard"):  # separately: an average would hide the hard cases
        mine = [x for x in scores if x.suite == suite]
        if mine:
            columns.append((suite.title(), summarize(mine)))
    names = sorted({r["company"] for r in records}, key=COMPANY_KEYS.index)
    # The model that produced the runs, not whichever one is configured now
    # (matters for --report-only).
    models = sorted({r["model"] for r in records if r.get("model")})
    if models:
        meta = meta | {"model": ", ".join(models)}
    run_tenders = {t: tenders[t] for t in sorted({r["tender"] for r in records})}
    text = report.render(columns, scores, run_tenders, meta | {"companies": names})
    (run_dir / "report.md").write_text(text)
    cost = report.cost_text(columns[0][1], meta.get("cost_note", "not priced"))
    return report.summary_table(columns, cost)


def _ocr() -> OcrEngine | None:
    from ingestion.parsing.ocr import TesseractOcr

    try:
        return TesseractOcr(get_settings().ocr_languages)
    except Exception:
        log.warning("Tesseract not available: scanned pages can't be read (run in the worker)")
        return None


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    tenders = load_tenders()
    if args.tenders:
        wanted = set(args.tenders.split(","))
        tenders = [t for t in tenders if t.id in wanted]
    if args.limit:
        tenders = tenders[: args.limit]
    companies = load_companies()
    keys: list[CompanyKey] = (
        [k for k in COMPANY_KEYS if k in args.companies.split(",")]
        if args.companies
        else list(COMPANY_KEYS)
    )

    llm: LLMClient = (
        perfect_reader(load_tenders(), list(companies.values()))
        if args.fake
        # One model per run: a fallback would mix two models into one score.
        else get_llm(fallbacks=False)
    )
    try:
        llm.ensure_ready()
    except LLMError as exc:
        print(exc, file=sys.stderr)
        return 1
    default = f"perfect-reader-{PROMPT_SET}" if args.fake else run_name(llm)
    run_dir = RESULTS / (args.run or default)
    run_dir.mkdir(parents=True, exist_ok=True)
    runs_file = run_dir / "runs.jsonl"
    meta = {
        "model": llm.model_name,
        "prompt_set": PROMPT_SET,
        "run": run_dir.name,
        "cost_note": "$0: Gemini free tier (no list price recorded)"
        if settings.llm_provider == "gemini" and not args.fake
        else "not priced",
    }
    if args.report_only:
        print(write_report(run_dir, meta))
        return 0

    engine = create_async_engine(eval_db_url(settings.database_url), pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    embedder = get_embedder()
    try:
        company_ids = await seed_companies(sessions, companies, date.today())
        store = InMemoryObjectStore()
        ocr = _ocr()
        tender_ids = {}
        for t in tenders:
            tender_ids[t.id] = await load_tender(sessions, store, embedder, ocr, t)
        print(f"Loaded {len(tenders)} tenders and {len(keys)} companies into the eval database.")

        done = {(r["tender"], r["company"]) for r in read_runs(runs_file)}
        todo = [(t, k) for t in tenders for k in keys if (t.id, k) not in done]
        print(f"{len(done)} analyses already in {runs_file}; {len(todo)} to run.\n")
        deps = eval_deps(sessions, embedder, llm, settings.extract_context_tokens)
        for n, (t, k) in enumerate(todo, start=1):
            try:
                record = await run_one(deps, t, k, tender_ids[t.id], company_ids[k])
            except RateLimitedError as exc:
                print(f"\nStopped: {exc}\nRe-run the same command later to resume.")
                break
            with runs_file.open("a") as f:
                f.write(json.dumps(record) + "\n")
            got = record.get("recommendation") or "crashed"
            mark = "✓" if got == record["expected"] else "✗"
            print(
                f"[{n}/{len(todo)}] {t.id} {k:<6} {mark} {got:<12} "
                f"(want {record['expected']}) {record['latency_s']:.0f}s"
            )
            write_report(run_dir, meta)
    finally:
        await engine.dispose()

    print("\n" + write_report(run_dir, meta))
    print(f"\nReport: {run_dir / 'report.md'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fake", action="store_true", help="perfect-reader fake LLM (free)")
    parser.add_argument("--limit", type=int, help="only the first N tenders")
    parser.add_argument("--tenders", help="comma-separated ids, e.g. T05,T07")
    parser.add_argument("--companies", help="comma-separated: strong,medium,weak")
    parser.add_argument("--run", help="results folder name (default: model and prompt set)")
    parser.add_argument("--reset-db", action="store_true", help="wipe and re-create the eval DB")
    parser.add_argument("--report-only", action="store_true", help="just rewrite report.md")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    setup_tracing("evals")
    if not args.report_only:
        dev_url = get_settings().database_url
        asyncio.run(ensure_database(dev_url))
        migrate(eval_db_url(dev_url), reset=args.reset_db)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
