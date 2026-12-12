"""Build the tender text an LLM sees: retrieved passages under a token budget.

Never the whole PDF (CLAUDE.md core rule). Instead:
1. Corrigenda in full, newest first: they're short and override everything,
   so missing one would make the whole analysis wrong.
2. Then several focused queries ("minimum turnover", "similar work", ...)
   through get_tender_chunks, interleaved round-robin by rank, so every topic
   gets its best passages in before any topic gets its fifth-best.
3. Deduplicate, stop at the budget.

Each passage gets a short ref (C1, C2, ...). The model cites refs, never
UUIDs; we map refs back to document ids, which also means a model can't
invent a document: an unknown ref simply fails citation validation.
"""

import asyncio
import uuid
from dataclasses import dataclass, field

from agents.tools import McpTools
from db.models.enums import ParseStatus, TenderDocKind
from ingestion.parsing.chunker import estimate_tokens
from mcp_servers.tender_mcp.schemas import ChunkHit, TenderDetail

MAX_PAGES_PER_CORRIGENDUM = 20


@dataclass
class Passages:
    refs: dict[str, ChunkHit] = field(default_factory=dict)
    token_count: int = 0
    dropped: int = 0  # retrieved but over budget

    def render(self) -> str:
        blocks = []
        for ref, c in self.refs.items():
            pages = (
                str(c.page_start) if c.page_start == c.page_end else f"{c.page_start}-{c.page_end}"
            )
            blocks.append(
                f'<passage ref="{ref}" document="{c.document_kind}" file="{c.filename}" '
                f'pages="{pages}">\n{c.text}\n</passage>'
            )
        return "\n\n".join(blocks)

    def document_of(self, ref: str) -> uuid.UUID | None:
        hit = self.refs.get(ref.strip())
        return hit.document_id if hit else None

    def chunk(self, ref: str) -> ChunkHit | None:
        return self.refs.get(ref.strip())


async def _corrigendum_chunks(tools: McpTools, tender: TenderDetail, node: str) -> list[ChunkHit]:
    docs = sorted(
        (
            d
            for d in tender.documents
            if d.kind == TenderDocKind.CORRIGENDUM and d.parse_status == ParseStatus.PARSED
        ),
        key=lambda d: d.added_at,
        reverse=True,  # newest first: later corrigenda take precedence
    )
    if not docs:
        return []
    max_pages = min(max(d.page_count or 1 for d in docs), MAX_PAGES_PER_CORRIGENDUM)
    res = await tools.get_tender_chunks(
        tender.tender_id,
        pages=list(range(1, max_pages + 1)),
        document_kinds=[TenderDocKind.CORRIGENDUM],
        top_k=20,
        node=node,
    )
    order = {d.document_id: i for i, d in enumerate(docs)}
    return sorted(
        (c for c in res.chunks if c.document_id in order),
        key=lambda c: (order[c.document_id], c.chunk_index),
    )


async def retrieve_passages(
    tools: McpTools,
    tender: TenderDetail,
    *,
    node: str,
    queries: list[str],
    budget_tokens: int,
    top_k: int = 6,
    include_corrigenda: bool = True,
) -> Passages:
    corrigenda = await _corrigendum_chunks(tools, tender, node) if include_corrigenda else []
    ranked = await asyncio.gather(
        *(
            tools.get_tender_chunks(tender.tender_id, query=q, top_k=top_k, node=node)
            for q in queries
        )
    )

    # Round-robin: rank 1 of every query, then rank 2 of every query, ...
    interleaved: list[ChunkHit] = []
    for rank in range(top_k):
        interleaved += [r.chunks[rank] for r in ranked if rank < len(r.chunks)]

    out = Passages()
    seen: set[uuid.UUID] = set()
    for i, chunk in enumerate([*corrigenda, *interleaved]):
        if chunk.chunk_id in seen:
            continue
        seen.add(chunk.chunk_id)
        cost = estimate_tokens(chunk.text)
        is_corrigendum = i < len(corrigenda)
        if not is_corrigendum and out.token_count + cost > budget_tokens:
            out.dropped += 1
            continue  # a smaller later passage may still fit
        out.refs[f"C{len(out.refs) + 1}"] = chunk
        out.token_count += cost
    return out
