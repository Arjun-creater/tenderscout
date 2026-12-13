"""tender-mcp: read-only access to tenders and their retrieved text.

Agents never query the database directly; this server is the boundary. It
enforces the "never send a whole tender PDF to the LLM" rule in code:
get_tender_chunks returns at most 20 chunks and requires a query or pages.
"""

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy import ColumnElement, Float, Select, func, null, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Tender, TenderChunk, TenderDocument
from db.models.enums import ChunkKind, TenderDocKind, TenderSource, TenderStatus
from ingestion.parsing.chunker import estimate_tokens
from mcp_servers.common.audit import Auditor
from mcp_servers.common.deps import ServerDeps
from mcp_servers.tender_mcp.schemas import (
    ChunkHit,
    CorrigendaResult,
    Corrigendum,
    ScreenedTender,
    ScreenResult,
    SearchTendersResult,
    TenderChunksResult,
    TenderDetail,
    TenderDocumentInfo,
    TenderSummary,
)

MAX_CHUNKS = 20
CORRIGENDUM_TOKEN_CAP = 4000
# Semantic search scans this many nearest chunks (HNSW index), then groups by tender.
SEMANTIC_CANDIDATES = 200
RRF_K = 60

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

INSTRUCTIONS = """\
Tender data for Indian government procurement (GeM, CPPP, state portals, manual uploads).
Typical flow: search_tenders -> get_tender -> get_tender_chunks with a focused query
for each thing you need to check (eligibility, EMD, penalties...) -> get_corrigenda,
because corrigenda override the original tender. Always cite page_start/page_end."""


def create_server(deps: ServerDeps) -> MCPServer:
    mcp = MCPServer("tender-mcp", instructions=INSTRUCTIONS, version="0.1.0")
    audited = Auditor(deps.sessions, "tender-mcp")

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def search_tenders(
        ctx: Context,
        query: Annotated[
            str | None,
            Field(description="What the company supplies or does, in plain words (any language)."),
        ] = None,
        source: TenderSource | None = None,
        status: TenderStatus = TenderStatus.OPEN,
        deadline_after: Annotated[
            datetime | None, Field(description="Default: now. Tenders with no deadline are kept.")
        ] = None,
        deadline_before: datetime | None = None,
        min_value: Annotated[Decimal | None, Field(ge=0, description="INR")] = None,
        max_value: Annotated[Decimal | None, Field(ge=0, description="INR")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> SearchTendersResult:
        """Find tenders by filters and, optionally, a natural-language query.

        With a query, matches tender text semantically (works across Hindi and
        English) and also matches title/organisation keywords, so tenders whose
        PDFs aren't ingested yet still show up. Without a query, returns the
        soonest deadlines first.
        """
        async with deps.sessions() as session:
            base = _tender_filters(
                status, source, deadline_after or datetime.now(UTC), deadline_before,
                min_value, max_value,
            )  # fmt: skip
            if not query:
                rows = await session.scalars(
                    base.order_by(Tender.bid_deadline.asc().nulls_last()).limit(limit)
                )
                tenders = list(rows)
                hits: dict[uuid.UUID, tuple[float | None, list[Any]]] = {
                    t.id: (None, []) for t in tenders
                }
            else:
                hits = await _hybrid_search(session, deps, base, query, limit)
                found = await session.scalars(select(Tender).where(Tender.id.in_(hits)))
                by_id = {t.id: t for t in found}
                tenders = [by_id[i] for i in hits if i in by_id]
            counts = await _document_counts(session, [t.id for t in tenders])
        return SearchTendersResult(
            tenders=[
                _summary(t, counts.get(t.id, 0), hits[t.id][0], hits[t.id][1]) for t in tenders
            ]
        )

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def get_tender(ctx: Context, tender_id: uuid.UUID) -> TenderDetail:
        """Full metadata for one tender plus its documents (main, corrigenda,
        annexures) with parse status, page counts and OCR page counts."""
        async with deps.sessions() as session:
            tender = await _get_tender_or_error(session, tender_id)
            docs = await session.execute(
                select(TenderDocument, func.count(TenderChunk.id))
                .outerjoin(TenderChunk, TenderChunk.tender_document_id == TenderDocument.id)
                .where(TenderDocument.tender_id == tender_id)
                .group_by(TenderDocument.id)
                .order_by(TenderDocument.created_at)
            )
            documents = [
                TenderDocumentInfo(
                    document_id=d.id,
                    kind=d.kind,
                    filename=d.filename,
                    parse_status=d.parse_status,
                    page_count=d.page_count,
                    ocr_page_count=d.ocr_page_count,
                    chunk_count=n,
                    added_at=d.created_at,
                )
                for d, n in docs.all()
            ]
        summary = _summary(tender, len(documents), None, [])
        deadline = tender.bid_deadline
        return TenderDetail(
            **summary.model_dump(),
            published_at=tender.published_at,
            source_url=tender.source_url,
            days_to_deadline=(deadline - datetime.now(UTC)).days if deadline else None,
            corrigendum_count=sum(d.kind is TenderDocKind.CORRIGENDUM for d in documents),
            documents=documents,
        )

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def get_tender_chunks(
        ctx: Context,
        tender_id: uuid.UUID,
        query: Annotated[
            str | None,
            Field(description="What to look for, e.g. 'minimum average annual turnover'."),
        ] = None,
        pages: Annotated[
            list[Annotated[int, Field(ge=1)]] | None,
            Field(description="Only chunks covering these 1-based pages (e.g. to verify a quote)."),
        ] = None,
        top_k: Annotated[int, Field(ge=1, le=MAX_CHUNKS)] = 8,
        kinds: Annotated[
            list[ChunkKind] | None, Field(description="Restrict to 'text' and/or 'table' chunks.")
        ] = None,
        document_kinds: list[TenderDocKind] | None = None,
    ) -> TenderChunksResult:
        """Retrieve the most relevant passages of one tender, with page numbers.

        Give a focused query (one topic per call) and/or specific pages. Never
        returns the whole document: at most 20 chunks, ranked by relevance when
        a query is given, otherwise in reading order.
        """
        if not query and not pages:
            raise ToolError("Provide a query and/or pages; whole-document reads are not allowed.")
        async with deps.sessions() as session:
            await _get_tender_or_error(session, tender_id)
            # Score column: cosine distance with a query, NULL without one.
            vec = (await deps.embedder.embed([query]))[0] if query else None
            distance = TenderChunk.embedding.cosine_distance(vec) if vec else null().cast(Float)
            stmt = (
                select(TenderChunk, TenderDocument.kind, TenderDocument.filename, distance)
                .join(TenderDocument, TenderDocument.id == TenderChunk.tender_document_id)
                .where(TenderChunk.tender_id == tender_id)
            )
            if kinds:
                stmt = stmt.where(TenderChunk.kind.in_(kinds))
            if document_kinds:
                stmt = stmt.where(TenderDocument.kind.in_(document_kinds))
            if pages:
                stmt = stmt.where(
                    or_(
                        *[
                            (TenderChunk.page_start <= p) & (TenderChunk.page_end >= p)
                            for p in pages
                        ]
                    )
                )
            if vec:
                stmt = stmt.where(TenderChunk.embedding.is_not(None)).order_by(distance)
            else:
                stmt = stmt.order_by(TenderDocument.created_at, TenderChunk.chunk_index)
            rows = (await session.execute(stmt.limit(top_k))).all()
        return TenderChunksResult(
            tender_id=tender_id,
            chunks=[
                ChunkHit(
                    chunk_id=c.id,
                    document_id=c.tender_document_id,
                    document_kind=doc_kind,
                    filename=filename,
                    chunk_index=c.chunk_index,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    kind=c.kind,
                    is_ocr=c.is_ocr,
                    score=_similarity(dist),
                    text=c.text,
                )
                for c, doc_kind, filename, dist in rows
            ],
        )

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def get_corrigenda(ctx: Context, tender_id: uuid.UUID) -> CorrigendaResult:
        """All corrigenda (amendments) of a tender, newest first, with their full text.

        Corrigenda change dates, quantities and eligibility rules of the
        original tender; where they conflict, the newest corrigendum wins.
        """
        async with deps.sessions() as session:
            await _get_tender_or_error(session, tender_id)
            docs = list(
                await session.scalars(
                    select(TenderDocument)
                    .where(
                        TenderDocument.tender_id == tender_id,
                        TenderDocument.kind == TenderDocKind.CORRIGENDUM,
                    )
                    .order_by(TenderDocument.created_at.desc())
                )
            )
            texts: dict[uuid.UUID, list[str]] = defaultdict(list)
            if docs:
                chunks = await session.scalars(
                    select(TenderChunk)
                    .where(TenderChunk.tender_document_id.in_([d.id for d in docs]))
                    .order_by(TenderChunk.chunk_index)
                )
                for c in chunks:
                    texts[c.tender_document_id].append(c.text)
        corrigenda = []
        for d in docs:
            text, truncated = _cap(merge_overlapping(texts[d.id]), CORRIGENDUM_TOKEN_CAP)
            corrigenda.append(
                Corrigendum(
                    document_id=d.id,
                    filename=d.filename,
                    added_at=d.created_at,
                    parse_status=d.parse_status,
                    page_count=d.page_count,
                    text=text,
                    truncated=truncated,
                )
            )
        return CorrigendaResult(tender_id=tender_id, corrigenda=corrigenda)

    @mcp.tool(annotations=READ_ONLY)
    @audited
    async def screen_tenders(
        ctx: Context,
        profile_text: Annotated[
            str,
            Field(
                min_length=3,
                max_length=4000,
                description="What the company does: sectors, products, past work.",
            ),
        ],
        states: Annotated[
            list[str],
            Field(description="Operating states; tenders elsewhere are dropped. Empty: any."),
        ] = [],  # noqa: B006  (pydantic copies defaults; this is the tool's JSON schema default)
        max_value: Annotated[Decimal | None, Field(ge=0, description="INR")] = None,
        min_days_to_deadline: Annotated[int, Field(ge=0, le=60)] = 3,
        min_value: Annotated[
            Decimal | None, Field(ge=0, description="INR; unpriced tenders still pass.")
        ] = None,
        exclude_tender_ids: Annotated[
            list[uuid.UUID], Field(max_length=5000, description="Already scored: skip.")
        ] = [],  # noqa: B006
        min_similarity: Annotated[float, Field(ge=0, le=1)] = 0.0,
        top_k: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> ScreenResult:
        """The cheap stages of tender matching, before any LLM sees a tender.

        1. SQL filters (free): open, enough days to prepare a bid, in one of the
           company's states (or national / unspecified), value within reach,
           and not already scored for this company.
        2. Embedding similarity (cheap): the profile text against each
           tender's listing vector and its best PDF chunk.

        Returns the count after each stage, so the funnel is measured.
        """
        now = datetime.now(UTC)
        async with deps.sessions() as session:
            open_q = _tender_filters(TenderStatus.OPEN, None, now, None, None, None)
            open_count = await _count(session, open_q)

            filtered = _tender_filters(
                TenderStatus.OPEN,
                None,
                now + timedelta(days=min_days_to_deadline),
                None,
                min_value,
                max_value,
                keep_unpriced=True,
            )
            if states:
                filtered = filtered.where(_in_states(states))
            if exclude_tender_ids:
                filtered = filtered.where(Tender.id.not_in(exclude_tender_ids))
            filtered_count = await _count(session, filtered)

            [vec] = await deps.embedder.embed([profile_text])
            ranked = await _screen_by_similarity(session, filtered, vec)
            above = [r for r in ranked if r.similarity >= min_similarity]
        return ScreenResult(
            open_tenders=open_count,
            after_filters=filtered_count,
            after_embedding=len(above),
            candidates=above[:top_k],
        )

    return mcp


# --- helpers -------------------------------------------------------------------


def _tender_filters(
    status: TenderStatus,
    source: TenderSource | None,
    deadline_after: datetime,
    deadline_before: datetime | None,
    min_value: Decimal | None,
    max_value: Decimal | None,
    *,
    keep_unpriced: bool = False,
) -> Select[Tender]:
    stmt = select(Tender).where(
        Tender.status == status,
        # Search and matching see public tenders only. A company's own upload is
        # private (owner_company_id) and this server has no notion of "who is
        # asking", so it never surfaces one; the owner analyses it directly.
        Tender.owner_company_id.is_(None),
        # Manual uploads often have no deadline yet; don't hide them.
        or_(Tender.bid_deadline.is_(None), Tender.bid_deadline >= deadline_after),
    )
    if source:
        stmt = stmt.where(Tender.source == source)
    if deadline_before:
        stmt = stmt.where(Tender.bid_deadline <= deadline_before)
    if min_value is not None:
        at_least = Tender.value_estimate >= min_value
        stmt = stmt.where(
            or_(Tender.value_estimate.is_(None), at_least) if keep_unpriced else at_least
        )
    if max_value is not None:
        within = Tender.value_estimate <= max_value
        # Many listings publish no value: unknown is not "too big".
        stmt = stmt.where(or_(Tender.value_estimate.is_(None), within) if keep_unpriced else within)
    return stmt


# Locations that mean "anywhere": these tenders pass any state filter.
NATIONAL = ("all india", "pan india", "pan-india", "anywhere in india")
SCREEN_PASSAGE_CHARS = 600


async def _count(session: AsyncSession, stmt: Select[Tender]) -> int:
    sub = stmt.with_only_columns(Tender.id).subquery()
    return int(await session.scalar(select(func.count()).select_from(sub)) or 0)


def _in_states(states: list[str]) -> ColumnElement[bool]:
    # Substring match on the free-text location ("Gurugram, Haryana"). A
    # tender with no location is kept: dropping it would hide real matches.
    terms = [Tender.location.ilike(f"%{s.strip()}%") for s in states if s.strip()]
    terms += [Tender.location.ilike(f"%{n}%") for n in NATIONAL]
    return or_(Tender.location.is_(None), *terms)


async def _screen_by_similarity(
    session: AsyncSession, filtered: Select[Tender], vec: list[float]
) -> list[ScreenedTender]:
    """Every filtered tender's similarity to the profile, best first.

    Similarity is the better of two signals: the listing vector (always
    there, short) and the best PDF chunk (richer, only once parsed). Taking
    the max lets a parsed tender win on detail without penalising listings
    that have no PDF yet. Tenders with neither vector are dropped here.
    """
    allowed = filtered.with_only_columns(Tender.id).subquery()
    listing_dist = Tender.listing_embedding.cosine_distance(vec)
    rows = (
        await session.execute(select(Tender, listing_dist).join(allowed, allowed.c.id == Tender.id))
    ).all()
    tenders = {t.id: t for t, _ in rows}
    listing = {t.id: _similarity(d) for t, d in rows}

    chunk_dist = TenderChunk.embedding.cosine_distance(vec)
    best: dict[uuid.UUID, tuple[float, str, int]] = {}
    nearest = await session.execute(
        select(TenderChunk.tender_id, chunk_dist, TenderChunk.text, TenderChunk.page_start)
        .join(allowed, allowed.c.id == TenderChunk.tender_id)
        .where(TenderChunk.embedding.is_not(None))
        .order_by(chunk_dist)
        .limit(SEMANTIC_CANDIDATES * 5)
    )
    for tid, dist, text, page in nearest.all():
        if tid not in best:  # rows arrive nearest-first
            best[tid] = (1.0 - float(dist), text, page)

    now = datetime.now(UTC)
    out = []
    for tid, t in tenders.items():
        passage = best.get(tid)
        scores = [x for x in (listing[tid], passage[0] if passage else None) if x is not None]
        if not scores:
            continue
        out.append(
            ScreenedTender(
                tender_id=t.id,
                source=t.source,
                source_ref=t.source_ref,
                title=t.title,
                organization=t.organization,
                category=t.category,
                location=t.location,
                value_estimate=t.value_estimate,
                bid_deadline=t.bid_deadline,
                days_to_deadline=(t.bid_deadline - now).days if t.bid_deadline else None,
                similarity=round(max(scores), 4),
                listing_similarity=listing[tid],
                passage_similarity=round(passage[0], 4) if passage else None,
                best_passage=passage[1][:SCREEN_PASSAGE_CHARS] if passage else None,
                best_passage_page=passage[2] if passage else None,
            )
        )
    # Ties broken by deadline (sooner first), then id, so runs are reproducible.
    far = datetime.max.replace(tzinfo=UTC)
    out.sort(key=lambda r: (-r.similarity, r.bid_deadline or far, str(r.tender_id)))
    return out


async def _hybrid_search(
    session: AsyncSession,
    deps: ServerDeps,
    base: Select[Tender],
    query: str,
    limit: int,
) -> dict[uuid.UUID, tuple[float | None, list[Any]]]:
    """Hybrid search: semantic hits (best chunk per tender) + keyword hits on
    listing fields, merged with Reciprocal Rank Fusion.

    Why RRF: similarity scores and full-text ranks are on different scales, so
    they can't be added. RRF uses only each list's *positions*:
    score = sum(1 / (60 + rank)). A tender found by both lists rises to the top,
    and an exact title match (e.g. a GeM listing with no PDF yet) is not buried
    under weakly related semantic hits. k=60 is the standard constant from the
    original RRF paper; it damps the advantage of rank 1 over rank 2.
    """
    allowed = base.with_only_columns(Tender.id).subquery()
    [vec] = await deps.embedder.embed([query])
    distance = TenderChunk.embedding.cosine_distance(vec)
    nearest = await session.execute(
        select(TenderChunk.tender_id, distance)
        .join(allowed, allowed.c.id == TenderChunk.tender_id)
        .where(TenderChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(SEMANTIC_CANDIDATES)
    )
    similarity: dict[uuid.UUID, float] = {}
    for tender_id, dist in nearest.all():
        similarity.setdefault(tender_id, 1.0 - float(dist))  # rows arrive nearest-first
    semantic_rank = {tid: i for i, tid in enumerate(similarity, start=1)}

    # 'simple' config: no English stemming, which would mangle Hindi / codes.
    document = func.to_tsvector(
        "simple",
        func.concat_ws(" ", Tender.title, Tender.organization, Tender.category, Tender.source_ref),
    )
    tsquery = func.websearch_to_tsquery("simple", query)
    keyword_hits = await session.scalars(
        base.with_only_columns(Tender.id)
        .where(document.op("@@")(tsquery))
        .order_by(func.ts_rank(document, tsquery).desc())
        .limit(SEMANTIC_CANDIDATES)
    )
    keyword_rank = {tid: i for i, tid in enumerate(keyword_hits, start=1)}

    def rrf(tid: uuid.UUID) -> float:
        return sum(1.0 / (RRF_K + r[tid]) for r in (semantic_rank, keyword_rank) if tid in r)

    # Ties (one list each, same position) go to the keyword match: an exact
    # term in the title is more precise evidence than embedding similarity.
    order = sorted(
        semantic_rank.keys() | keyword_rank.keys(),
        key=lambda tid: (rrf(tid), tid in keyword_rank),
        reverse=True,
    )[:limit]
    ranked: dict[uuid.UUID, tuple[float | None, list[Any]]] = {}
    for tid in order:
        via = [
            name for name, r in (("semantic", semantic_rank), ("keyword", keyword_rank)) if tid in r
        ]
        score = round(similarity[tid], 4) if tid in similarity else None
        ranked[tid] = (score, via)
    return ranked


async def _document_counts(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = await session.execute(
        select(TenderDocument.tender_id, func.count())
        .where(TenderDocument.tender_id.in_(ids))
        .group_by(TenderDocument.tender_id)
    )
    return {tid: n for tid, n in rows.tuples()}


async def _get_tender_or_error(session: AsyncSession, tender_id: uuid.UUID) -> Tender:
    tender = await session.get(Tender, tender_id)
    if tender is None:
        raise ToolError(f"No tender with id {tender_id}. Use search_tenders to find valid ids.")
    return tender


def _summary(
    t: Tender, document_count: int, score: float | None, matched_via: list[Any]
) -> TenderSummary:
    return TenderSummary(
        tender_id=t.id,
        source=t.source,
        source_ref=t.source_ref,
        title=t.title,
        organization=t.organization,
        category=t.category,
        location=t.location,
        value_estimate=t.value_estimate,
        emd_amount=t.emd_amount,
        bid_deadline=t.bid_deadline,
        status=t.status,
        document_count=document_count,
        score=score,
        matched_via=matched_via,
    )


def _similarity(distance: float | None) -> float | None:
    return None if distance is None else round(1.0 - float(distance), 4)


def merge_overlapping(texts: list[str]) -> str:
    """Rebuild a document's text from its chunks without the chunk overlap.

    Consecutive chunks repeat whole trailing paragraphs or a trailing sentence
    run (see the chunker). Drop a leading paragraph of the next chunk when it
    already ended the text so far.
    """
    paragraphs: list[str] = []
    for text in texts:
        parts = [p for p in text.split("\n\n") if p]
        while (
            parts
            and paragraphs
            and (parts[0] in paragraphs[-5:] or paragraphs[-1].endswith(parts[0]))
        ):
            parts.pop(0)
        paragraphs.extend(parts)
    return "\n\n".join(paragraphs)


def _cap(text: str, max_tokens: int) -> tuple[str, bool]:
    if estimate_tokens(text) <= max_tokens:
        return text, False
    # ~4 chars/token: cut on a paragraph boundary near the limit.
    cut = text[: max_tokens * 4]
    return cut[: cut.rfind("\n\n")] if "\n\n" in cut else cut, True
