"""코드에서 OpenAPI 계약을 만들어 docs/api/openapi.json으로 쓴다(S4 계약의 기준).

uv run python -m sari.api.openapi
"""

import json
from pathlib import Path

from sari.api.main import app

OPENAPI_PATH = Path(__file__).resolve().parents[3] / "docs" / "api" / "openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    OPENAPI_PATH.parent.mkdir(parents=True, exist_ok=True)
    OPENAPI_PATH.write_text(render(), encoding="utf-8", newline="\n")
