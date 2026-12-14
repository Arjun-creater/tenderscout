"""APP_ENV=production refuses dev secrets and hides the API docs."""

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.main import create_app
from core.config import Settings, get_settings, production_problems

LIVE: dict[str, Any] = {
    "app_env": "production",
    "database_url": "postgresql+asyncpg://tenderscout:Zq8v1Lr4Tm2Wx7Kp@postgres:5432/tenderscout",
    "s3_access_key": "tenderscout-store",
    "s3_secret_key": "Hn3Qe9Vb6Js1Yc8Rf",
    "app_base_url": "https://tenderscout.in",
    "smtp_host": "smtp.mailprovider.example",
    "smtp_from": "TenderScout <alerts@tenderscout.in>",
}


def _settings(**over: Any) -> Settings:
    return Settings(_env_file=None, **{**LIVE, **over})


def test_a_complete_production_setup_passes() -> None:
    assert production_problems(_settings()) == []


def test_dev_is_never_checked() -> None:
    assert production_problems(Settings(_env_file=None, app_env="dev")) == []


@pytest.mark.parametrize(
    ("over", "names"),
    [
        ({"database_url": "postgresql+asyncpg://tenderscout:change-me@db/t"}, "DATABASE_URL"),
        ({"s3_secret_key": "change-me-minio"}, "S3_SECRET_KEY"),
        ({"s3_access_key": "minioadmin"}, "S3_ACCESS_KEY"),
        ({"app_base_url": "http://localhost:3000"}, "APP_BASE_URL"),
        ({"smtp_host": "mailpit"}, "SMTP_HOST"),
        ({"smtp_from": "TenderScout <digest@tenderscout.local>"}, "SMTP_FROM"),
    ],
)
def test_each_dev_default_is_named(over: dict[str, Any], names: str) -> None:
    [problem] = production_problems(_settings(**over))
    assert problem.startswith(names)


def test_cloudflare_embeddings_need_their_credentials() -> None:
    [problem] = production_problems(_settings(embeddings="cloudflare"))
    assert problem.startswith("CLOUDFLARE_ACCOUNT_ID")
    ready = _settings(
        embeddings="cloudflare", cloudflare_account_id="acct", cloudflare_api_token="tok"
    )
    assert production_problems(ready) == []


def test_email_is_optional() -> None:
    """No SMTP at all is allowed (no resets, no digest); a half-set-up one isn't."""
    assert production_problems(_settings(smtp_host=None, smtp_from="")) == []
    assert production_problems(_settings(smtp_host="", smtp_from="")) == []
    [problem] = production_problems(_settings(smtp_from=""))
    assert problem.startswith("SMTP_FROM")


def test_the_api_refuses_to_start_with_dev_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "app_env", "production")
    with pytest.raises(RuntimeError, match="Not ready for production"):
        create_app()


async def test_production_hides_the_api_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in LIVE.items():
        monkeypatch.setattr(get_settings(), key, value)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await c.get(path)).status_code == 404
