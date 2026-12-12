"""Write the API's OpenAPI schema to apps/web/openapi.json.

The web app's TypeScript types are generated from this file
(`npm run api:types`), so the frontend fails to compile when the API changes
shape, instead of breaking at runtime. tests/test_openapi_contract.py fails
when this file is stale: run `make web-types` after changing an API model.
"""

import json
from pathlib import Path

from apps.api.main import create_app

TARGET = Path(__file__).resolve().parents[1] / "apps" / "web" / "openapi.json"


def schema_text() -> str:
    return json.dumps(create_app().openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    TARGET.write_text(schema_text(), encoding="utf-8")
    print(f"Wrote {TARGET.relative_to(Path.cwd())}")
