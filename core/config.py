"""Application settings, loaded from environment / .env.

One Settings object for api, worker and (later) MCP servers so config lives in
exactly one place.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Fixed in the DB schema (tender_chunks.embedding, companies.profile_embedding).
# 1024 = bge-m3: runs locally, free, multilingual (Hindi + English tenders).
# Changing this requires a new migration.
EMBEDDING_DIM = 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://tenderscout:change-me@localhost:5432/tenderscout"
    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "change-me-minio"
    s3_bucket: str = "tender-pdfs"

    health_check_timeout_s: float = 2.0

    # Embeddings: HuggingFace text-embeddings-inference (TEI) serving bge-m3.
    embedder_url: str = "http://localhost:8080"
    embedding_model: str = "BAAI/bge-m3"
    embed_batch_size: int = 32  # TEI's default max client batch

    # Ingestion
    max_upload_mb: int = 50
    ocr_languages: str = "eng+hin"
    chunk_target_tokens: int = 800
    chunk_overlap_tokens: int = 120

    # Fetchers: identify ourselves honestly and go slowly.
    fetch_user_agent: str = "TenderScoutBot/0.1 (+https://github.com/your-org/tenderscout)"
    fetch_min_interval_s: float = 2.0  # per host
    fetch_max_pages: int = 5  # listing pages per run, per portal


@lru_cache
def get_settings() -> Settings:
    return Settings()
