"""Text embeddings behind one interface.

HttpEmbedder calls a HuggingFace text-embeddings-inference (TEI) server running
bge-m3 (the `embedder` service in docker-compose). Running the model in its own
service keeps torch (~2 GB) out of the worker image and lets us scale or swap
the model without touching application code.

CloudflareEmbedder calls Workers AI's hosted bge-m3 instead (EMBEDDINGS=cloudflare):
the same model, so the vectors live in the same space and nothing else changes,
but there's no 3 GB container to run. Same interface, so callers don't know.

FakeEmbedder is deterministic and offline, for tests.
"""

import hashlib
import math
import re
from typing import Protocol

import httpx

from core.config import EMBEDDING_DIM, get_settings


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class EmbeddingError(RuntimeError):
    pass


class HttpEmbedder:
    def __init__(
        self,
        base_url: str,
        model_name: str,
        batch_size: int = 32,
        transport: httpx.AsyncBaseTransport | None = None,  # tests inject a MockTransport
    ) -> None:
        self._base_url = base_url
        self._model_name = model_name
        self._batch_size = batch_size
        self._transport = transport

    @property
    def model_name(self) -> str:
        return self._model_name

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        # A client per call, not one stored on self: an httpx.AsyncClient is bound to
        # the event loop it was created on, and Celery tasks run a new loop each time.
        async with httpx.AsyncClient(
            base_url=self._base_url, timeout=120, transport=self._transport
        ) as client:
            for i in range(0, len(texts), self._batch_size):
                out.extend(await self._embed_batch(client, texts[i : i + self._batch_size]))
        return out

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        # normalize: unit vectors, so cosine distance == 1 - dot product.
        # truncate: over-long inputs are cut by the server instead of erroring;
        # the chunker already keeps chunks well under bge-m3's 8192-token limit.
        r = await client.post("/embed", json={"inputs": batch, "normalize": True, "truncate": True})
        r.raise_for_status()
        vectors: list[list[float]] = r.json()
        if len(vectors) != len(batch) or any(len(v) != EMBEDDING_DIM for v in vectors):
            raise EmbeddingError(
                f"embedder returned {len(vectors)} vectors for {len(batch)} inputs, "
                f"expected dim {EMBEDDING_DIM}"
            )
        return vectors


CLOUDFLARE_API = "https://api.cloudflare.com/client/v4"
CLOUDFLARE_BGE_M3 = "@cf/baai/bge-m3"


class CloudflareEmbedder:
    """bge-m3 on Cloudflare Workers AI.

    model_name stays "BAAI/bge-m3": it's what's stored with each chunk, and it
    is the same model as the local TEI one, so both kinds of vector can mix.
    """

    def __init__(
        self,
        account_id: str,
        api_token: str,
        model_name: str = "BAAI/bge-m3",
        batch_size: int = 32,
        transport: httpx.AsyncBaseTransport | None = None,  # tests inject a MockTransport
    ) -> None:
        self._url = f"{CLOUDFLARE_API}/accounts/{account_id}/ai/run/{CLOUDFLARE_BGE_M3}"
        self._token = api_token
        self._model_name = model_name
        self._batch_size = batch_size
        self._transport = transport

    @property
    def model_name(self) -> str:
        return self._model_name

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        async with httpx.AsyncClient(
            timeout=120,
            transport=self._transport,
            headers={"Authorization": f"Bearer {self._token}"},
        ) as client:
            for i in range(0, len(texts), self._batch_size):
                out.extend(await self._embed_batch(client, texts[i : i + self._batch_size]))
        return out

    async def _embed_batch(self, client: httpx.AsyncClient, batch: list[str]) -> list[list[float]]:
        r = await client.post(self._url, json={"text": batch})
        if r.status_code >= 400:
            # Cloudflare's own message, never the request (it carries the token).
            raise EmbeddingError(f"Cloudflare Workers AI error {r.status_code}: {r.text[:200]}")
        body = r.json()
        vectors = (body.get("result") or {}).get("data") if body.get("success") else None
        if not isinstance(vectors, list) or len(vectors) != len(batch):
            raise EmbeddingError(
                f"Cloudflare Workers AI: unexpected response for {len(batch)} inputs"
            )
        if any(len(v) != EMBEDDING_DIM for v in vectors):
            raise EmbeddingError(f"Cloudflare Workers AI: expected dim {EMBEDDING_DIM}")
        # TEI is asked for unit vectors (cosine distance = 1 - dot product);
        # normalise here too so both sources store the same kind of vector.
        return [_unit(v) for v in vectors]


def _unit(v: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


class FakeEmbedder:
    """Hashed bag-of-words vectors: same text -> same vector, shared words -> closer.

    Good enough to test that retrieval ranks the obviously relevant chunk first,
    without a model.
    """

    model_name = "fake-embedder"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(texts)
        return [self._vector(t) for t in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        for word in re.findall(r"\w+", text.lower()):
            h = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=4).digest(), "big")
            v[h % EMBEDDING_DIM] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]


def get_embedder() -> Embedder:
    s = get_settings()
    if s.embeddings == "cloudflare":
        if not (s.cloudflare_account_id and s.cloudflare_api_token):
            raise EmbeddingError(
                "EMBEDDINGS=cloudflare needs CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN"
            )
        return CloudflareEmbedder(
            s.cloudflare_account_id,
            s.cloudflare_api_token.get_secret_value(),
            s.embedding_model,
            s.embed_batch_size,
        )
    return HttpEmbedder(s.embedder_url, s.embedding_model, s.embed_batch_size)
