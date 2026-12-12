"""Load the eval dataset into a database and run the bid graph on it.

The eval uses its own database (`tenderscout_eval`, same server), so runs
never touch the demo data and can be wiped with `--reset-db`. Inside it, the
pipeline is the real one: PDFs go through parsing, OCR and embedding, the
graph reads tenders and companies only through the MCP servers (in-process
here, the same servers the API uses over HTTP), and the scoring is unchanged.
Only the LLM varies: a real provider, or evals/fake.py.

Each (tender, company) run becomes one JSON record holding everything the
metrics need: the extracted requirements, check results, risks, the
recommendation, which document each citation points to, token usage and
wall-clock time.
"""

import hashlib
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from mcp.server.mcpserver import MCPServer
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from agents.checkpoint import make_serializer
from agents.prompts import PROMPT_SET
from agents.runner import run_bid_analysis
from core.embeddings import Embedder
from core.llm import LLMClient, LLMRateLimitError
from core.storage import ObjectStore, tender_document_key
from db.models import Company, CompanyDocument, PastProject, Tender, TenderDocument
from db.models.enums import ParseStatus, TenderDocKind, TenderSource
from evals.fake import source_ref
from evals.render import pdf_path
from evals.schema import CompanyKey, EvalCompany, TenderLabel
from ingestion.parsing.ocr import OcrEngine
from ingestion.pipeline import ingest_document
from mcp_servers.common.deps import ServerDeps
from mcp_servers.company_mcp.server import create_server as create_company_server
from mcp_servers.tender_mcp.server import create_server as create_tender_server

EVAL_DB = "tenderscout_eval"
DOC_KIND = {
    "main": TenderDocKind.MAIN,
    "annexure": TenderDocKind.ANNEXURE,
    "corrigendum": TenderDocKind.CORRIGENDUM,
}


def eval_db_url(dev_url: str) -> str:
    return make_url(dev_url).set(database=EVAL_DB).render_as_string(hide_password=False)


async def ensure_database(dev_url: str) -> None:
    """CREATE DATABASE tenderscout_eval if it's missing (it can't run in a transaction)."""
    engine = create_async_engine(dev_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": EVAL_DB}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{EVAL_DB}"'))
    finally:
        await engine.dispose()


# --- loading the dataset -------------------------------------------------------------


async def seed_companies(
    sessions: async_sessionmaker[AsyncSession],
    companies: dict[CompanyKey, EvalCompany],
    today: date,
) -> dict[CompanyKey, uuid.UUID]:
    """Create the eval companies once (looked up by GSTIN); return their ids."""
    ids: dict[CompanyKey, uuid.UUID] = {}
    async with sessions() as session, session.begin():
        for key, c in companies.items():
            existing = await session.scalar(select(Company.id).where(Company.gstin == c.gstin))
            if existing is not None:
                ids[key] = existing
                continue
            row = Company(
                id=uuid.uuid4(),
                name=c.name,
                gstin=c.gstin,
                pan=c.gstin[2:12],
                msme_category=c.msme_category,
                state=c.state,
                annual_turnover={fy: str(v) for fy, v in c.turnover.items()},
                net_worth=Decimal(c.net_worth_inr),
                sectors=c.sectors,
                operating_states=[c.state],
            )
            row.documents = [
                CompanyDocument(
                    doc_type=d.doc_type,
                    title=d.title,
                    file_key=f"eval/{key}/{d.doc_type}.pdf",
                    valid_until=today + timedelta(days=d.valid_days)
                    if d.valid_days is not None
                    else None,
                )
                for d in c.documents
            ]
            row.past_projects = [
                PastProject(
                    title=p.title,
                    client_name=p.client_name,
                    client_type=p.client_type,
                    value=Decimal(p.value_inr),
                    start_date=today - timedelta(days=p.ended_days_ago + 90),
                    end_date=today - timedelta(days=p.ended_days_ago),
                    completion_cert_key=f"eval/{key}/cc{i}.pdf" if p.certificate else None,
                )
                for i, p in enumerate(c.projects)
            ]
            session.add(row)
            ids[key] = row.id
    return ids


async def load_tender(
    sessions: async_sessionmaker[AsyncSession],
    store: ObjectStore,
    embedder: Embedder,
    ocr: OcrEngine | None,
    label: TenderLabel,
) -> uuid.UUID:
    """Create the tender and ingest its PDFs, unless that's already done."""
    async with sessions() as session, session.begin():
        tender = await session.scalar(
            select(Tender).where(
                Tender.source == TenderSource.MANUAL, Tender.source_ref == source_ref(label.id)
            )
        )
        if tender is None:
            tender = Tender(
                id=uuid.uuid4(),
                source=TenderSource.MANUAL,
                source_ref=source_ref(label.id),
                title=label.title,
                organization=label.organization,
                value_estimate=Decimal(label.value_inr) if label.value_inr else None,
                bid_deadline=datetime.now(UTC) + timedelta(days=label.deadline_days),
            )
            session.add(tender)
            await session.flush()
            for doc in label.documents:
                doc_id = uuid.uuid4()
                data = pdf_path(label.id, doc.kind).read_bytes()
                session.add(
                    TenderDocument(
                        id=doc_id,
                        tender_id=tender.id,
                        kind=DOC_KIND[doc.kind],
                        filename=f"{label.id}-{doc.kind}.pdf",
                        file_key=tender_document_key(tender.id, doc_id),
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                )
        tender_id = tender.id
        docs = (
            await session.scalars(
                select(TenderDocument).where(TenderDocument.tender_id == tender_id)
            )
        ).all()
        pending = [(d.id, d.file_key, d.kind) for d in docs if d.parse_status != ParseStatus.PARSED]

    kinds = {v: k for k, v in DOC_KIND.items()}
    for doc_id, key, kind in pending:
        # Put the bytes (again) first: the store may be in-memory and fresh.
        await store.put(key, pdf_path(label.id, kinds[kind]).read_bytes())
        result = await ingest_document(sessions, doc_id, store, embedder, ocr)
        if result.status != ParseStatus.PARSED:
            raise RuntimeError(f"{label.id}: {kinds[kind]} did not parse: {result}")
    return tender_id


async def document_kinds(
    sessions: async_sessionmaker[AsyncSession], tender_id: uuid.UUID
) -> dict[str, str]:
    """Tender document id -> main / annexure / corrigendum, to score citations."""
    async with sessions() as session:
        rows = (
            await session.execute(
                select(TenderDocument.id, TenderDocument.kind).where(
                    TenderDocument.tender_id == tender_id
                )
            )
        ).all()
    return {str(i): str(k) for i, k in rows}


# --- running ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvalDeps:
    sessions: async_sessionmaker[AsyncSession]
    llm: LLMClient
    tender_mcp: MCPServer
    company_mcp: MCPServer
    extract_context_tokens: int


def eval_deps(
    sessions: async_sessionmaker[AsyncSession],
    embedder: Embedder,
    llm: LLMClient,
    extract_context_tokens: int,
) -> EvalDeps:
    server = ServerDeps(sessions=sessions, embedder=embedder)
    return EvalDeps(
        sessions=sessions,
        llm=llm,
        tender_mcp=create_tender_server(server),
        company_mcp=create_company_server(server),
        extract_context_tokens=extract_context_tokens,
    )


class RateLimitedError(Exception):
    """The provider's quota ran out mid-run: stop, keep what's done, resume later."""


def _dump(items: list[Any]) -> list[dict[str, Any]]:
    return [i.model_dump(mode="json") for i in items]


async def run_one(
    deps: EvalDeps,
    label: TenderLabel,
    company: CompanyKey,
    tender_id: uuid.UUID,
    company_id: uuid.UUID,
) -> dict[str, Any]:
    """Run the graph up to the human decision and record what it produced."""
    started = time.perf_counter()
    record: dict[str, Any] = {
        "tender": label.id,
        "company": company,
        "expected": str(label.expected[company]),
        "model": deps.llm.model_name,
        "prompt_set": PROMPT_SET,
        "documents": await document_kinds(deps.sessions, tender_id),
    }
    try:
        out = await run_bid_analysis(
            company_id=company_id,
            tender_id=tender_id,
            llm=deps.llm,
            sessions=deps.sessions,
            tender_mcp=deps.tender_mcp,
            company_mcp=deps.company_mcp,
            checkpointer=InMemorySaver(serde=make_serializer()),  # never resumed: no decision
            extract_context_tokens=deps.extract_context_tokens,
        )
    except LLMRateLimitError as exc:
        raise RateLimitedError(str(exc)) from exc
    except Exception as exc:
        # A crash is a result too (the system failed on this tender), not a harness bug.
        return record | {
            "error": f"{type(exc).__name__}: {exc}"[:500],
            "latency_s": round(time.perf_counter() - started, 2),
        }

    state = out.state
    errors = list(state.get("errors", []))
    if any(LLMRateLimitError.RATE_LIMIT_MARK in e for e in errors):
        # A checker caught the quota error and carried on; the verdict would be
        # "needs review because of an error", which says nothing about quality.
        raise RateLimitedError(next(e for e in errors if "rate limit" in e))
    assessment = out.assessment
    return record | {
        "analysis_id": str(out.analysis_id),
        "status": str(out.status),
        "recommendation": str(assessment.recommendation),
        "score": assessment.score,
        "reasons": assessment.reasons,
        "requirements": _dump(state.get("requirements", [])),
        "results": _dump(state.get("results", [])),
        "risks": _dump(state.get("risks", [])),
        "usage": _dump(state.get("llm_usage", [])),
        "errors": errors,
        "latency_s": round(time.perf_counter() - started, 2),
    }
