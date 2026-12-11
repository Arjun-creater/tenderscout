"""HttpEmbedder against a mocked TEI server (no model, no network)."""

import json

import httpx
import pytest

from core.config import EMBEDDING_DIM
from core.embeddings import EmbeddingError, FakeEmbedder, HttpEmbedder


def _tei(
    dim: int = EMBEDDING_DIM, requests: list[dict[str, object]] | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if requests is not None:
            requests.append(body)
        return httpx.Response(200, json=[[0.1] * dim for _ in body["inputs"]])

    return httpx.MockTransport(handler)


async def test_batches_requests_and_asks_for_normalized_vectors() -> None:
    seen: list[dict[str, object]] = []
    embedder = HttpEmbedder(
        "http://tei", "BAAI/bge-m3", batch_size=2, transport=_tei(requests=seen)
    )

    vectors = await embedder.embed([f"text {i}" for i in range(5)])

    assert len(vectors) == 5
    assert [len(r["inputs"]) for r in seen] == [2, 2, 1]  # type: ignore[arg-type]
    assert all(r["normalize"] is True and r["truncate"] is True for r in seen)


async def test_wrong_dimension_is_an_error_not_silent_corruption() -> None:
    embedder = HttpEmbedder("http://tei", "other-model", transport=_tei(dim=768))
    with pytest.raises(EmbeddingError):
        await embedder.embed(["x"])


async def test_server_error_raises() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await HttpEmbedder("http://tei", "m", transport=transport).embed(["x"])


async def test_fake_embedder_is_deterministic_and_unit_length() -> None:
    e = FakeEmbedder()
    [a], [b] = await e.embed(["EMD exemption"]), await e.embed(["EMD exemption"])
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-9
