"""The routes the open edition alone serves (its link to Postory Cloud), as their own small OpenAPI document.

``openapi.json`` is the running edition's, so the cloud's copy of it never lists them, while the web app's calls to
them live in the shared ``front/src/services``. The front's contract lock reads both.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from ._index import AppIndex
from ._resolver import LiteralResolver


def open_routes(index: AppIndex, resolver: LiteralResolver) -> dict[str, Any]:
    # The router itself, not ``app.edition_parts``: under the cloud that name is the cloud's module.
    from app.api.routes.cloud_link import router

    app = FastAPI()
    app.include_router(router, prefix="/api")
    spec = app.openapi()
    return {"paths": spec["paths"], "schemas": spec.get("components", {}).get("schemas", {})}
