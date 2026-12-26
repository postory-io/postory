"""The FE/BE contract gate.

`back/openapi.json` is what `front/src/types/api.generated.ts` was generated from. If this
test fails, a public API shape changed — that failure IS the review signal.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

COMMITTED = Path(__file__).resolve().parents[3] / "openapi.json"


@pytest.mark.integration
def test_openapi_schema_matches_the_committed_snapshot(fastapi_app):
    live = json.loads(json.dumps(fastapi_app.openapi(), sort_keys=True))
    committed = json.loads(COMMITTED.read_text(encoding="utf-8"))
    assert live == committed, (
        "OpenAPI schema drifted. Run:\n"
        "  docker compose exec -T back python -m scripts.dump_openapi\n"
        "  cd front && npm run types:api"
    )
