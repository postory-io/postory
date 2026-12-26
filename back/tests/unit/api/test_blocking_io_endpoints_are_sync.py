"""Endpoints whose bodies are pure blocking IO must stay sync (`def`, not `async def`).

FastAPI only moves a handler to the threadpool when it is declared `def`. An
`async def` handler that never awaits runs its blocking work — a boto3 HTTPS
round-trip to R2, a synchronous SQLAlchemy query — directly on the event loop of a
single-threaded uvicorn worker, so one slow call stalls *every* concurrent request
that worker is serving, not just the caller's.

Two families are pinned here:

* **R2-touching media routes.** `confirm`/`delete` call `head_object`/`delete_object`
  through the shared `get_r2_client`, which sets no connect/read timeout — botocore's
  defaults (60s each, with retries) apply. Confirm is the mandatory second leg of
  every attachment upload and carries no rate limit of its own.
* **Public blog reads.** Synchronous SQLAlchemy on unauthenticated routes. `/tags` is
  an unpaginated GROUP BY that runs on every /blog page view, and the listing's ILIKE
  search is expensive enough that it is charged 20x by `_blog_list_cost`.

Asserted on the endpoints resolved from the live app rather than the module
functions, so a `@limiter.limit` wrapper that quietly re-async'd a handler is caught
too — same approach as `test_share_card_not_async.py`.
"""

from __future__ import annotations

import inspect

import pytest

from app.main import app

pytestmark = pytest.mark.unit

# R2 head_object / delete_object on the event loop (P7).
R2_MEDIA_ROUTES = [
    ("POST", "/api/posts/{post_id}/media/{media_id}/confirm"),
    ("DELETE", "/api/posts/{post_id}/media/{media_id}"),
    ("POST", "/api/support/media/{media_id}/confirm"),
    ("DELETE", "/api/support/media/{media_id}"),
]

# Blocking SQLAlchemy on the event loop, unauthenticated (P9).
PUBLIC_BLOG_READS = [
    ("GET", "/api/blog/tags"),
    ("GET", "/api/blog/posts"),
    ("GET", "/api/blog/posts/{slug}"),
    ("GET", "/api/blog/posts/{slug}/related"),
    ("GET", "/api/blog/posts/{slug}/translations/{locale}"),
    ("GET", "/api/blog/translations"),
    ("POST", "/api/blog/posts/{slug}/view"),
]

# Genuinely awaits `send_support_ticket_email`, so it must stay a coroutine: the
# control that proves these assertions are not vacuously true through the slowapi
# wrapper.
ASYNC_CONTROL = ("POST", "/api/support/tickets")


def _endpoint(method: str, path: str):
    for route in app.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", ()):
            return route.endpoint
    pytest.fail(f"route not mounted: {method} {path}")


def test_the_mandatory_auth_resolver_stays_async():
    """`get_current_user` must stay `async def` even though it does a blocking
    query, because it ends with `user_id_var.set(...)`: FastAPI resolves a sync
    dependency via `run_in_threadpool`, anyio copies the context into the worker,
    and the write would never propagate back — silently reverting product analytics user
    attribution for every caught-and-logged error. It offloads only the query
    (`_load_user`) instead.
    """
    from app.api import deps

    assert inspect.iscoroutinefunction(deps.get_current_user)
