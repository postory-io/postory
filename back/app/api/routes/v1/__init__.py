"""The public ``/api/v1`` API: Postory's operations for
scripts and agents, authenticated by a ``pst_`` API key.

Each module's router takes the key per route (``ApiCaller``), never on the
prefix: ``/api/v1/calendar``, ``/api/v1/planner``, ``/api/v1/notifications``
and ``/api/v1/scheduled-posts`` are the web app's routes on the user session.
A public route is marked by its ``x-postory-operation``; that marker, not the
path, is what :func:`public_openapi` collects, so the app routes under the
same prefix never enter the public document.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.routes.v1 import (
    accounts,
    archive,
    elements,
    bulk,
    deliveries,
    deliveries_write,
    drafts,
    drafts_write,
    feeds,
    generations,
    images,
    imports,
    insights,
    instructions,
    labels,
    me,
    media,
    media_library,
    post_automation,
    post_format,
    post_links,
    posts,
    published_posts,
    sets,
    skills,
    tool_connectors,
    videos,
    voices,
    webhooks,
)
from app.config import settings
from app.edition_text import sold
from app.middleware.rate_limit import limiter

OPERATION_KEY = "x-postory-operation"
OPENAPI_RATE_LIMIT = "60/minute"

#: Field descriptions of the item models a REST body shares with an MCP tool's
#: input (``mcp/draft_inputs``, ``tools_bulk``, ``tools_reply``). Written into
#: this document only: on the model they would be served in every MCP
#: session's tool schemas, which state these rules in the tool's own
#: description (``draft_inputs.NewPart``'s comment; the catalog budget).
#: ``tests/unit/api_v1/test_v1_field_docs.py`` fails on a component or field
#: this names that the document lacks.
SHARED_FIELD_DOCS: dict[str, dict[str, str]] = {
    "NewPart": {
        "text": "The part's text, up to 25,000 characters (each network's own limit is checked at publish: "
        "`chars`, `limit` and `fits` in the answer).",
    },
    "ThreadPart": {
        "text": "The part's text, up to 25,000 characters (each network's own limit is checked at publish: "
        "`chars`, `limit` and `fits` in the answer).",
        "delay_seconds": "Parts 2..N: seconds after the previous part goes out before this one does, 0 "
        "(straight after) or 60-7200. Part 1 has none.",
    },
    "EditPart": {
        "text": "The part's text, up to 25,000 characters. A part with neither text nor media is refused.",
        "id": "The part's `id` from `GET /drafts/{post_id}`, to keep that part; part 1 has none (`null`).",
        "media_ids": "Omitted: the part keeps its media. A list (ids from `GET /drafts/{post_id}`) is the part's "
        "whole media in order; what it leaves out moves back to part 1. Nothing is deleted.",
        "delay_seconds": "Parts 2..N: seconds after the previous part, 0 (straight after) or 60-7200. Omitted: "
        "the part keeps its wait.",
    },
    "NewVersion": {
        "connection_id": "The account this version is for: one of the draft's `connection_ids`.",
        "parts": "That account's own thread, text only, 1 to 25 parts; media stays on the shared parts.",
    },
    "EditVersion": {
        "connection_id": "The account this version is for: one of the draft's accounts.",
        "parts": "REPLACES that account's own thread, text only, 1 to 25 parts.",
        "use_shared_text": "`true` drops the account's own text: it takes the shared `parts` again.",
    },
    "NewPost": {
        "parts": "This post's thread, 1 to 25 parts in order, part 1 first; text only.",
        "connection_ids": "This post's accounts (`connection_id`s from `GET /accounts`), the first primary. "
        "Omitted: the request's `connection_ids`, else the default account.",
        "labels": "This post's label names. Omitted: the request's `labels`.",
        "first_comment": "This post's first comment. Omitted: the request's `first_comment`.",
        "scheduled_at": 'When to publish this post on each of its accounts: ISO 8601 (in your Postory time zone when it has '
        'no offset), 2 minutes to 30 days from now, or `"next_slot"`. Omitted: the request\'s `scheduled_at`; '
        "neither: it stays a draft.",
        "post_type": "This post's kind of post on the accounts whose network offers it. Omitted: the "
        "request's `post_type`.",
        "network_settings": "This post's per-account post settings, `{connection_id: {field: value}}`, as the "
        "request's `network_settings` takes them. Omitted: the request's `network_settings`.",
        "asset_ids": "Media library files for this post's part 1, in this order: ids from `GET /media-library`, or the `asset_id` of a generated image or video.",
    },
    "GenerationImage": {
        "model": "An image model's `id` from `options.image.models`. Omitted: the default model.",
        "aspect": "One of `options.image.aspects`. Omitted: the composer's default.",
        "resolution": "One of that model's `resolutions`. Omitted: its `default_resolution`.",
    },
    "BulkDraftItem": {"post_id": "The draft's `post_id`."},
    "BulkDeliveryItem": {
        "post_id": "`schedule`: the draft's `post_id`.",
        "scheduled_at": '`schedule` and `reschedule`: ISO 8601 (in your Postory time zone when it has no offset), 2 minutes to 30 days '
        'from now; `schedule` also takes `"next_slot"` (`slots_off` when the account\'s posting slots are off).',
        "scheduled_post_id": "`reschedule` and `cancel`: the queued delivery's id (`GET /deliveries`).",
        "return_to_draft": "`cancel`: default `true`, the post becomes an editable draft again.",
    },
    "ReplyItem": {
        "reply_to": "The received reply to answer: an item's `id` from `GET /replies-to-answer` or "
        "`GET /archive/received-replies`; each at most once per batch.",
        "text": "The answer's text, up to 25,000 characters. On X leave out a leading `@handle` (X adds it); "
        "the other networks send it as written.",
    },
}

router = APIRouter(prefix="/v1")
# `bulk` before `drafts_write` / `deliveries`: its literal `/drafts/bulk` and
# `/deliveries/bulk` must match before the `{post_id}` / `{task_id}` templates.
for _module in (
    me, accounts, bulk, drafts, drafts_write, post_automation, post_links, posts, post_format, published_posts,
    deliveries, deliveries_write, media,
    media_library, archive, insights, imports, images, videos, voices, webhooks, feeds, generations, skills, elements, instructions, labels,
    sets, tool_connectors,
):
    router.include_router(_module.router)


def public_routes(app) -> list[APIRoute]:
    """Every public v1 route of ``app`` — those naming their operation."""
    return [
        r for r in app.routes
        if isinstance(r, APIRoute) and OPERATION_KEY in (r.openapi_extra or {})
    ]


def public_openapi(app) -> dict[str, Any]:
    """The OpenAPI document of the public API only, with the bearer scheme."""
    doc = get_openapi(
        title="Postory API",
        version=settings.app_version,
        description=(
            "Postory's public API: accounts, drafts, posts, deliveries, media, replies, "
            "archive, insights, imports, AI images, AI videos, post formatting, labels, skills, elements, AI instructions, tool connectors, RSS feeds and webhooks — the same "
            "operations as Postory's MCP server. Authenticate with an API key from Postory → "
            "Settings → API keys: `Authorization: Bearer pst_…`. Errors are RFC 9457 problem+json; branch "
            f"on `code`. Calls share the rate limits{sold(' and credit prices')} of Postory's "
            "MCP server. Webhooks: the signed events Postory sends to your endpoints."
        ),
        routes=public_routes(app),
        webhooks=webhooks.events_router.routes,
    )
    # No `servers`: a client resolves the paths against the origin it read this
    # document from, so the same file is right on every stack.
    schemas = doc.setdefault("components", {}).setdefault("schemas", {})
    for name, fields in SHARED_FIELD_DOCS.items():
        properties = schemas.get(name, {}).get("properties", {})
        for field, text in fields.items():
            if field in properties:
                properties[field]["description"] = text
    doc["components"]["securitySchemes"] = {
        "apiKey": {"type": "http", "scheme": "bearer", "bearerFormat": "pst_ API key"}
    }
    doc["security"] = [{"apiKey": []}]
    return doc


_DOC_CACHE: dict[int, dict[str, Any]] = {}


@router.get("/openapi.json", include_in_schema=False)
@limiter.limit(OPENAPI_RATE_LIMIT)
async def get_public_openapi(request: Request) -> JSONResponse:
    """Public and static: no key, no user data; per-IP rate limit."""
    app = request.app
    doc = _DOC_CACHE.get(id(app))
    if doc is None:
        doc = _DOC_CACHE[id(app)] = public_openapi(app)
    return JSONResponse(doc)
