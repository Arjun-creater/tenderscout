"""The web app's API types are generated from apps/web/openapi.json; it must
match the API, or the frontend is typed against an API that no longer exists."""

from scripts.export_openapi import TARGET, schema_text


def test_web_openapi_schema_is_current() -> None:
    assert TARGET.exists(), "run `make web-types`"
    assert TARGET.read_text(encoding="utf-8") == schema_text(), (
        "apps/web/openapi.json is stale: run `make web-types`"
    )
