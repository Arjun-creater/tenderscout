"""Schema tests against a real Postgres + pgvector (skipped if not running)."""

import uuid
from decimal import Decimal

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from core.config import EMBEDDING_DIM
from db.models import (
    Analysis,
    AuditLog,
    Base,
    Company,
    Tender,
    TenderChunk,
    TenderDocument,
)
from db.models.enums import AnalysisStatus, TenderSource
from tests.conftest import alembic_config

pytestmark = pytest.mark.db


def _unit_vec(i: int) -> list[float]:
    v = [0.0] * EMBEDDING_DIM
    v[i] = 1.0
    return v


async def _tender_with_doc(session: AsyncSession, ref: str = "GEM/2026/B/1") -> TenderDocument:
    tender = Tender(source=TenderSource.GEM, source_ref=ref, title="Supply of laptops")
    doc = TenderDocument(
        tender=tender, filename="bid.pdf", file_key=f"t/{ref}.pdf", sha256="a" * 64
    )
    session.add(doc)
    await session.flush()
    return doc


async def test_migration_matches_models(migrated_db_url: str) -> None:
    """Fails if someone edits a model without writing a migration (or vice versa)."""
    engine = create_async_engine(migrated_db_url)
    async with engine.connect() as conn:
        diff = await conn.run_sync(
            lambda c: compare_metadata(MigrationContext.configure(c), Base.metadata)
        )
    await engine.dispose()
    assert diff == []


def test_downgrade_then_upgrade_roundtrip(migrated_db_url: str) -> None:
    cfg = alembic_config(migrated_db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def test_vector_search_orders_by_cosine_distance(session: AsyncSession) -> None:
    doc = await _tender_with_doc(session)
    for i in range(3):
        session.add(
            TenderChunk(
                document=doc,
                tender_id=doc.tender_id,
                chunk_index=i,
                page_start=i + 1,
                page_end=i + 1,
                text=f"chunk {i}",
                embedding=_unit_vec(i),
            )
        )
    await session.flush()

    rows = await session.scalars(
        select(TenderChunk)
        .where(TenderChunk.tender_id == doc.tender_id)
        .order_by(TenderChunk.embedding.cosine_distance(_unit_vec(2)))
        .limit(1)
    )
    best = rows.one()
    assert best.chunk_index == 2
    assert best.page_start == 3  # page number survives the round trip for citations


async def test_duplicate_tender_from_same_source_rejected(session: AsyncSession) -> None:
    await _tender_with_doc(session, ref="DUP-1")
    session.add(Tender(source=TenderSource.GEM, source_ref="DUP-1", title="again"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_page_numbers_are_one_based(session: AsyncSession) -> None:
    doc = await _tender_with_doc(session)
    session.add(
        TenderChunk(
            document=doc,
            tender_id=doc.tender_id,
            chunk_index=0,
            page_start=0,
            page_end=0,
            text="x",
        )
    )
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_analysis_defaults_and_audit_survives_delete(session: AsyncSession) -> None:
    company = Company(name="Sharma Electricals", annual_turnover={"2024-25": "12500000.00"})
    doc = await _tender_with_doc(session)
    analysis = Analysis(
        company=company,
        tender_id=doc.tender_id,
        model_name="fake-llm",
        prompt_version="extract_v1",
    )
    session.add(analysis)
    await session.flush()
    session.add(
        AuditLog(
            analysis_id=analysis.id,
            tool="get_tender_chunks",
            input={"tender_id": str(doc.tender_id)},
            latency_ms=12,
            cost_usd=Decimal("0.000150"),
        )
    )
    await session.flush()

    assert analysis.status == AnalysisStatus.PENDING
    assert analysis.requirements == []

    await session.delete(analysis)
    await session.flush()
    audit = (await session.scalars(select(AuditLog))).one()
    session.expire(audit)
    await session.refresh(audit)
    assert audit.analysis_id is None  # ON DELETE SET NULL
    assert isinstance(audit.id, int)
    assert uuid.UUID(audit.input["tender_id"]) == doc.tender_id
