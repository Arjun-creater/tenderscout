"""The eval harness end to end, offline: real ingestion, MCP servers, graph and
scoring on two eval tenders, with the perfect-reader fake instead of an LLM.

If the harness, the oracle and the pipeline agree, a perfect reader gets
every requirement and every verdict right.
"""

from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.embeddings import FakeEmbedder
from core.storage import InMemoryObjectStore
from evals.fake import perfect_reader
from evals.harness import eval_deps, load_tender, run_one, seed_companies
from evals.metrics import score_run, summarize
from evals.schema import COMPANY_KEYS, load_companies, load_tenders
from ingestion.parsing.ocr import FakeOcr

pytestmark = pytest.mark.db

# T04: everyone can bid. T05: a corrigendum lowers the turnover threshold.
# T33: either/or experience criteria. T35: criteria waived for MSEs.
TENDERS = [t for t in load_tenders() if t.id in ("T04", "T05", "T33", "T35")]
COMPANIES = load_companies()


async def test_perfect_reader_scores_perfectly(
    sessions: async_sessionmaker[AsyncSession],
    store: InMemoryObjectStore,
    embedder: FakeEmbedder,
) -> None:
    today = date.today()
    company_ids = await seed_companies(sessions, COMPANIES, today)
    # Big context budget: with the fake embedder, ranking is arbitrary, so
    # retrieve everything (these tenders are a few pages each).
    llm = perfect_reader(load_tenders(), list(COMPANIES.values()))
    deps = eval_deps(sessions, embedder, llm, extract_context_tokens=50_000)

    records = []
    for t in TENDERS:
        tender_id = await load_tender(sessions, store, embedder, FakeOcr(), t)
        # Loading again is a no-op: the eval resumes without re-ingesting.
        assert await load_tender(sessions, store, embedder, FakeOcr(), t) == tender_id
        for key in COMPANY_KEYS:
            records.append(await run_one(deps, t, key, tender_id, company_ids[key]))

    assert all("error" not in r for r in records), [r.get("error") for r in records]
    by_id = {t.id: t for t in TENDERS}
    scores = [score_run(r, by_id[r["tender"]], COMPANIES[r["company"]], today) for r in records]
    s = summarize(scores)
    assert s.verdict_accuracy == 1.0, [(x.tender, x.company, x.got, x.expected) for x in scores]
    assert s.precision == s.recall == s.citation_page == s.status_accuracy == 1.0
    assert s.corrigendum_ok == 1.0
    # The record carries what the report needs.
    r = records[0]
    assert r["model"] == "fake-llm" and r["prompt_set"] and r["usage"] and r["latency_s"] >= 0
