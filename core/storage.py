"""Object storage behind a tiny interface.

The app only ever needs put/get/exists/delete on PDFs, so that is the whole interface.
S3ObjectStore talks to MinIO (or AWS S3, or any S3-compatible store);
InMemoryObjectStore is for tests.
"""

import asyncio
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.exceptions import ClientError

if TYPE_CHECKING:  # stubs are a dev dependency; not installed in the runtime image
    from mypy_boto3_s3 import S3Client

from core.config import get_settings


class ObjectStore(Protocol):
    async def put(self, key: str, data: bytes, content_type: str = "application/pdf") -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def exists(self, key: str) -> bool: ...
    async def delete(self, key: str) -> None: ...


class S3ObjectStore:
    def __init__(self, client: "S3Client", bucket: str) -> None:
        self._s3 = client
        self._bucket = bucket

    # boto3 is synchronous; to_thread keeps the event loop free during uploads.
    async def put(self, key: str, data: bytes, content_type: str = "application/pdf") -> None:
        await asyncio.to_thread(
            self._s3.put_object, Bucket=self._bucket, Key=key, Body=data, ContentType=content_type
        )

    async def get(self, key: str) -> bytes:
        def _get() -> bytes:
            return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()

        return await asyncio.to_thread(_get)

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self._s3.head_object, Bucket=self._bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    async def delete(self, key: str) -> None:
        # S3 delete is idempotent: deleting a missing key is not an error.
        await asyncio.to_thread(self._s3.delete_object, Bucket=self._bucket, Key=key)


class InMemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, key: str, data: bytes, content_type: str = "application/pdf") -> None:
        self.objects[key] = data

    async def get(self, key: str) -> bytes:
        return self.objects[key]

    async def exists(self, key: str) -> bool:
        return key in self.objects

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


@lru_cache  # boto3 clients are thread-safe and loop-independent, so caching is fine
def get_object_store() -> ObjectStore:
    s = get_settings()
    client = boto3.client(
        "s3",
        endpoint_url=s.s3_endpoint_url,
        aws_access_key_id=s.s3_access_key,
        aws_secret_access_key=s.s3_secret_key,
    )
    return S3ObjectStore(client, s.s3_bucket)


def tender_document_key(tender_id: object, document_id: object) -> str:
    """One place that decides the MinIO layout: tenders/<tender>/<document>.pdf."""
    return f"tenders/{tender_id}/{document_id}.pdf"
