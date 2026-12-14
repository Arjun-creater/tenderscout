"""HttpEmbedder against a mocked TEI server (no model, no network)."""

import json

import httpx
import pytest
from pydantic import SecretStr

from core.config import EMBEDDING_DIM, get_settings
from core.embeddings import (
    CloudflareEmbedder,
    EmbeddingError,
    FakeEmbedder,
    HttpEmbedder,
    get_embedder,
)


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


# --- Cloudflare Workers AI (EMBEDDINGS=cloudflare) ----------------------------------


def _workers_ai(
    seen: list[httpx.Request], dim: int = EMBEDDING_DIM, scale: float = 3.0
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        texts = json.loads(request.content)["text"]
        data = [[scale] * dim for _ in texts]  # not unit length, on purpose
        return httpx.Response(
            200, json={"success": True, "result": {"shape": [len(texts), dim], "data": data}}
        )

    return httpx.MockTransport(handler)


async def test_cloudflare_batches_and_returns_unit_vectors() -> None:
    seen: list[httpx.Request] = []
    embedder = CloudflareEmbedder("acct123", "tok", batch_size=2, transport=_workers_ai(seen))

    vectors = await embedder.embed([f"text {i}" for i in range(5)])

    assert len(vectors) == 5
    assert [len(json.loads(r.content)["text"]) for r in seen] == [2, 2, 1]
    assert all(str(r.url).endswith("/accounts/acct123/ai/run/@cf/baai/bge-m3") for r in seen)
    assert all(r.headers["authorization"] == "Bearer tok" for r in seen)
    # Same kind of vector as TEI's normalize=True, so cosine search still works.
    assert all(abs(sum(x * x for x in v) - 1.0) < 1e-9 for v in vectors)
    # Stored with each chunk: the same model as the local embedder.
    assert embedder.model_name == "BAAI/bge-m3"


async def test_cloudflare_errors_never_show_the_token() -> None:
    def denied(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"success": False, "errors": [{"message": "denied"}]})

    embedder = CloudflareEmbedder("acct", "secret-token-xyz", transport=httpx.MockTransport(denied))
    with pytest.raises(EmbeddingError) as err:
        await embedder.embed(["x"])
    assert "403" in str(err.value) and "secret-token-xyz" not in str(err.value)


async def test_cloudflare_wrong_dimension_is_an_error() -> None:
    embedder = CloudflareEmbedder("a", "t", transport=_workers_ai([], dim=768))
    with pytest.raises(EmbeddingError):
        await embedder.embed(["x"])


def test_get_embedder_picks_the_configured_source(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    assert isinstance(get_embedder(), HttpEmbedder)  # default: our own TEI container

    monkeypatch.setattr(s, "embeddings", "cloudflare")
    monkeypatch.setattr(s, "cloudflare_account_id", None)
    with pytest.raises(EmbeddingError, match="CLOUDFLARE_ACCOUNT_ID"):
        get_embedder()

    monkeypatch.setattr(s, "cloudflare_account_id", "acct")
    monkeypatch.setattr(s, "cloudflare_api_token", SecretStr("tok"))
    assert isinstance(get_embedder(), CloudflareEmbedder)
