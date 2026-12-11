"""Chunking invariants, on synthetic documents (no PDF needed)."""

import itertools
import re

from db.models.enums import ChunkKind
from ingestion.parsing.chunker import chunk_document, estimate_tokens
from ingestion.parsing.types import ParsedDocument, ParsedPage


def _para(page: int, i: int, words: int = 40) -> str:
    return f"Clause {page}.{i} " + " ".join(f"word{page}x{i}x{w}" for w in range(words)) + "."


def _doc(pages: int = 6, paras: int = 8, words: int = 40) -> ParsedDocument:
    return ParsedDocument(
        [ParsedPage(p, [_para(p, i, words) for i in range(paras)]) for p in range(1, pages + 1)]
    )


def _strip_markers(text: str) -> str:
    return re.sub(r"\[page \d+\]", "", text)


def test_no_text_lost_and_pages_valid() -> None:
    doc = _doc()
    chunks = chunk_document(doc, target=300, overlap=60)
    joined = "\n".join(c.text for c in chunks)
    for page in doc.pages:
        for block in page.blocks:
            assert block in joined
    for c in chunks:
        assert 1 <= c.page_start <= c.page_end <= len(doc.pages)
        # The chunk's text really comes from the pages it claims.
        pages_in_text = {int(m) for m in re.findall(r"Clause (\d+)\.", c.text)}
        assert pages_in_text <= set(range(c.page_start, c.page_end + 1))


def test_chunks_respect_target_size() -> None:
    chunks = chunk_document(_doc(), target=300, overlap=60)
    assert len(chunks) > 3
    assert all(c.token_count <= 300 * 1.1 for c in chunks)


def test_indices_are_sequential_in_page_order() -> None:
    chunks = chunk_document(_doc(), target=300, overlap=60)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert [c.page_start for c in chunks] == sorted(c.page_start for c in chunks)


def test_consecutive_chunks_overlap_by_whole_paragraphs() -> None:
    # ~45-token paragraphs: whole trailing paragraphs fit in the overlap budget.
    chunks = chunk_document(_doc(pages=1, paras=30, words=12), target=300, overlap=120)
    assert len(chunks) > 2
    for a, b in itertools.pairwise(chunks):
        a_paras, b_paras = a.text.split("\n\n"), b.text.split("\n\n")
        k = len(a_paras) - a_paras.index(b_paras[0])  # paragraphs carried from a
        assert b_paras[:k] == a_paras[-k:]  # b starts with a's last k whole paragraphs
        assert estimate_tokens("\n\n".join(b_paras[:k])) <= 120


def test_overlap_uses_trailing_sentences_of_a_long_paragraph() -> None:
    # Paragraphs bigger than the overlap budget: carry their last sentences.
    para = " ".join(f"Sentence {i} of the clause says something specific." for i in range(8))
    doc = ParsedDocument([ParsedPage(1, [para, para.replace("clause", "rule")])])
    chunks = chunk_document(doc, target=150, overlap=40)
    assert len(chunks) >= 2
    a, b = chunks[0], chunks[1]
    carried = b.text.split("\n\n")[0]
    assert a.text.endswith(carried)
    assert carried.startswith("Sentence")  # cut at a sentence boundary
    assert estimate_tokens(carried) <= 40


def test_prefers_page_breaks_so_citations_stay_precise() -> None:
    # Each page is ~170 tokens: enough to close a chunk at the page break.
    chunks = chunk_document(_doc(pages=4, paras=2, words=60), target=800, overlap=120)
    assert [(c.page_start, c.page_end) for c in chunks] == [(1, 1), (2, 2), (3, 3), (4, 4)]
    assert all("[page" not in c.text for c in chunks)


def test_multi_page_chunk_gets_page_markers() -> None:
    # Tiny pages can't fill a chunk alone, so they are merged, with markers.
    doc = ParsedDocument([ParsedPage(1, ["Short intro."]), ParsedPage(2, ["Short body."])])
    [chunk] = chunk_document(doc, target=800, overlap=120)
    assert (chunk.page_start, chunk.page_end) == (1, 2)
    assert chunk.text == "[page 1]\n\nShort intro.\n\n[page 2]\n\nShort body."


def test_oversized_paragraph_is_split_at_sentences() -> None:
    sentence = "The bidder shall comply with clause {} in full. "
    long_para = "".join(sentence.format(i) for i in range(200))
    chunks = chunk_document(ParsedDocument([ParsedPage(1, [long_para])]), target=200, overlap=0)
    assert len(chunks) > 1
    assert all(c.token_count <= 220 for c in chunks)
    assert all(c.text.rstrip().endswith(".") for c in chunks)  # split at sentence ends
    assert _strip_markers(" ".join(c.text for c in chunks)).split() == long_para.split()


def test_small_table_is_one_whole_chunk() -> None:
    table = "|A|B|\n|---|---|\n|1|turnover Rs 2 crore|\n|2|ISO 9001|"
    doc = ParsedDocument([ParsedPage(1, ["Intro paragraph."], tables=[table])])
    chunks = chunk_document(doc)
    tables = [c for c in chunks if c.kind is ChunkKind.TABLE]
    assert [t.text for t in tables] == [table]
    assert tables[0].page_start == tables[0].page_end == 1


def test_large_table_split_by_rows_with_header_repeated() -> None:
    header = "|S.No|Item|Requirement|\n|---|---|---|"
    rows = [f"|{i}|item {i}|" + "requirement text " * 8 + "|" for i in range(120)]
    table = "\n".join([header, *rows])
    doc = ParsedDocument([ParsedPage(3, [], tables=[table])])
    parts = [c for c in chunk_document(doc, target=300) if c.kind is ChunkKind.TABLE]

    assert len(parts) > 1
    for part in parts:
        assert part.text.startswith(header)
        assert part.page_start == 3
    body_rows = [line for p in parts for line in p.text.splitlines()[2:]]
    assert body_rows == rows  # every row exactly once, in order, none split


def test_devanagari_counts_as_more_tokens_than_ascii() -> None:
    assert estimate_tokens("निविदा" * 10) > estimate_tokens("tender" * 10)
