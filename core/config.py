"""Application settings, loaded from environment / .env.

One Settings object for api, worker and (later) MCP servers so config lives in
exactly one place.
"""

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

# Fixed in the DB schema (tender_chunks.embedding, companies.profile_embedding).
# 1024 = bge-m3: runs locally, free, multilingual (Hindi + English tenders).
# Changing this requires a new migration.
EMBEDDING_DIM = 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "production" turns off the API docs and makes the API refuse to start
    # with dev-default secrets or localhost URLs (production_problems below).
    app_env: Literal["dev", "test", "production"] = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://tenderscout:change-me@localhost:5432/tenderscout"
    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "change-me-minio"
    s3_bucket: str = "tender-pdfs"

    health_check_timeout_s: float = 2.0

    # Embeddings: bge-m3, from one of two places (same model, same vectors):
    # - local: our own HuggingFace text-embeddings-inference (TEI) container.
    #   Free and private, but the biggest thing we run (~3 GB RAM, 2.3 GB model).
    # - cloudflare: Workers AI's @cf/baai/bge-m3. No container, so the whole
    #   stack fits a 2-4 GB server; tender text is sent to Cloudflare.
    embeddings: Literal["local", "cloudflare"] = "local"
    embedder_url: str = "http://localhost:8080"
    embedding_model: str = "BAAI/bge-m3"
    embed_batch_size: int = 32  # TEI's default max client batch
    cloudflare_account_id: str | None = None
    cloudflare_api_token: SecretStr | None = None  # Workers AI: Read permission is enough

    # Ingestion
    max_upload_mb: int = 50
    # Uploaded PDFs (tenders and attachments) per company per rolling 24 hours.
    max_uploads_per_day: int = 20

    # Abuse limits for a public site. Each analysis and question makes LLM
    # calls on a shared quota, and reset emails go to someone's inbox, so each
    # is capped (counted from the database: no extra store, survives restarts).
    max_analyses_per_day: int = 10  # per company, rolling 24 hours
    max_questions_per_day: int = 40  # per company, rolling 24 hours
    max_reset_emails_per_hour: int = 3  # per account
    max_signups_per_hour: int = 30  # whole site: slows scripted mass sign-ups

    # Demo mode (apps/api/demo.py): set DEMO_EMAIL to an existing account and
    # the login page's "Try the demo" logs anyone in as it, no password. That
    # account gets a read-only profile and these tighter limits, and what
    # visitors make there is removed after demo_keep_hours (pinned examples stay).
    demo_email: str | None = None
    demo_max_analyses_per_day: int = 3
    demo_max_uploads_per_day: int = 2
    demo_max_questions_per_day: int = 10
    demo_keep_hours: int = 24
    ocr_languages: str = "eng+hin"
    chunk_target_tokens: int = 800
    chunk_overlap_tokens: int = 120

    # Fetchers: identify ourselves honestly and go slowly.
    fetch_user_agent: str = "TenderScoutBot/0.1 (+https://tenderscout.in/about)"
    fetch_min_interval_s: float = 2.0  # per host
    # Listing pages per sort order per run (GeM: 10 bids a page, two sort
    # orders, so 15 pages is up to 300 bids and 30 requests, about a minute
    # at fetch_min_interval_s).
    fetch_max_pages: int = 15

    # LLM (core/llm). Credentials, in the order the client uses them:
    # 1. ANTHROPIC_API_KEY from the environment or .env (read here because
    #    pydantic-settings loads .env into Settings, not into os.environ, so
    #    the SDK alone would never see a key that's only in .env);
    # 2. otherwise the SDK's own lookup: ANTHROPIC_AUTH_TOKEN, or an
    #    `ant auth login` profile.
    # SecretStr keeps the key out of reprs, logs and tracebacks.
    anthropic_api_key: SecretStr | None = None
    # Which LLMClient get_llm() builds. "gemini" runs on Google's free tier
    # (prompts may be used by Google: demo data only, see docs/agents.md).
    llm_provider: Literal["anthropic", "gemini", "groq"] = "anthropic"
    gemini_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY")
    )
    gemini_free_tier: bool = True  # cost is recorded as $0 on the free tier
    # Free-tier capacity on the newest models is shed first under load (503s).
    # After the SDK's retries, an overloaded request is re-sent to this model.
    gemini_fallback_model: str | None = "gemini-3.5-flash-lite"
    # Groq (core/llm/groq_client.py): a second free tier, used as a fallback.
    groq_api_key: SecretStr | None = None
    groq_free_tier: bool = True
    # Models to try, in order, when the main one (LLM_PROVIDER / LLM_MODEL)
    # is rate-limited or down: "provider:model,provider:model". Empty = none.
    # e.g. gemini:gemini-3.5-flash-lite,groq:openai/gpt-oss-120b
    # Evals ignore it: a score must come from one model (see core/llm/fallback.py).
    llm_fallbacks: str = ""
    # How long to skip a rate-limited model when the provider doesn't say.
    llm_fallback_cooldown_s: float = 60.0
    # Tracing (core/tracing.py): OpenTelemetry spans sent over OTLP/HTTP.
    # Unset = off. Local Phoenix: http://phoenix:6006/v1/traces in Docker.
    tracing_endpoint: str | None = None
    # Extra OTLP headers, "k=v,k2=v2" (e.g. Langfuse's Basic auth). Secret.
    tracing_headers: SecretStr | None = None
    # Put prompt variables and LLM / tool outputs on spans. Off by default:
    # they hold company data. Turn on only for a local collector.
    tracing_capture_content: bool = False
    llm_model: str | None = None  # None: the provider's default (DEFAULT_MODELS)
    llm_max_tokens: int = 16000
    llm_timeout_s: float = 180.0
    # On a safety refusal, the API re-runs the request on a fallback model
    # inside the same call (server-side; see core/llm/anthropic.py).
    llm_refusal_fallback: bool = True

    # Agents
    extract_context_tokens: int = 12000  # budget of tender text per extraction call
    tender_mcp_url: str = "http://localhost:8101/mcp"
    company_mcp_url: str = "http://localhost:8102/mcp"
    # LangGraph checkpoints live in their own Postgres schema, created with
    # its tables by the saver's own setup() (agents/checkpoint.py), so
    # Alembic never sees or fights over them.
    checkpoint_schema: str = "langgraph"
    # SSE progress events per analysis (a capped Redis Stream) expire after this.
    events_ttl_s: int = 24 * 3600

    # Matching funnel (agents/matching_graph.py)
    match_top_k: int = 20  # the most tenders the LLM sees per company per run
    # bge-m3 cosine. A junk floor, not a relevance test: on the demo data,
    # unrelated listings scored 0.45-0.50 and relevant ones 0.48-0.61, so the
    # ranges overlap and the LLM rerank does the real separation.
    match_min_similarity: float = 0.35
    match_min_days_to_deadline: int = 3
    match_max_value_multiple: int = 5  # x the company's average annual turnover
    # Savings are priced at this model's list price, whatever model ran.
    match_reference_model: str = "claude-opus-5-5"

    # Daily digest (notifications/)
    digest_min_score: int = 60  # LLM rerank score needed to be notified
    digest_max_items: int = 10
    app_base_url: str = "http://localhost:3000"  # links in the digest (the web app)
    # Origins allowed to call the API from a browser (comma-separated).
    web_origins: str = "http://localhost:3000"
    telegram_bot_token: SecretStr | None = None
    smtp_host: str | None = None  # unset: email digests are skipped
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_from: str = "TenderScout <digest@tenderscout.local>"


DEFAULT_MODELS = {
    "anthropic": "claude-opus-5-5",
    # Pinned rather than "gemini-flash-latest": the newest model is the most
    # overloaded on the free tier (measured: 503s), and a pinned id keeps runs
    # comparable. Google may still serve a newer version under this id; the
    # version that actually answered is recorded per call (Usage.model).
    "gemini": "gemini-3.5-flash",
    "groq": "openai/gpt-oss-120b",
}


def checkpoint_db_url(settings: Settings) -> str:
    """The app URL in libpq form for psycopg (the checkpointer's driver).

    SQLAlchemy uses asyncpg ('postgresql+asyncpg://'); langgraph-checkpoint-
    postgres is built on psycopg 3, which takes a plain 'postgresql://' URL.
    """
    return (
        make_url(settings.database_url)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )


def llm_model(settings: Settings) -> str:
    return settings.llm_model or DEFAULT_MODELS[settings.llm_provider]


# Dev defaults that must never reach a live site.
_DEV_SECRETS = {"change-me", "change-me-minio", "minioadmin"}


def production_problems(s: Settings) -> list[str]:
    """What is still set up for a laptop, when APP_ENV=production. Empty = OK.

    The API refuses to start on any of these (apps/api/main.py), so a missing
    setting fails the deploy loudly instead of running with a known password
    or sending password-reset links to localhost.
    """
    if s.app_env != "production":
        return []
    problems = []
    db_password = make_url(s.database_url).password or ""
    if db_password in _DEV_SECRETS or len(db_password) < 16:
        problems.append("DATABASE_URL / POSTGRES_PASSWORD: use a random password of 16+ characters")
    if s.s3_secret_key in _DEV_SECRETS or len(s.s3_secret_key) < 16:
        problems.append("S3_SECRET_KEY: use a random secret of 16+ characters")
    if s.s3_access_key in _DEV_SECRETS:
        problems.append("S3_ACCESS_KEY: don't use the default")
    if not s.app_base_url.startswith("https://") or "localhost" in s.app_base_url:
        problems.append("APP_BASE_URL: the site's public https:// address (used in emailed links)")
    if s.embeddings == "cloudflare" and not (s.cloudflare_account_id and s.cloudflare_api_token):
        problems.append(
            "CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN: needed for EMBEDDINGS=cloudflare"
        )
    # Email is optional: with SMTP_HOST unset the site runs without password
    # resets or the email digest (the API logs a warning). Set, it must be real.
    if s.smtp_host == "mailpit":
        problems.append("SMTP_HOST: a real mail server, or leave it unset to run without email")
    if s.smtp_host and (not s.smtp_from or s.smtp_from.rstrip(">").endswith(".local")):
        problems.append("SMTP_FROM: an address on your own domain")
    return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
