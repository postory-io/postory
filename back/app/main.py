import hashlib
import json
import logging
import math
import re
import sys
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from app.request_context import request_id_var

from fastapi import FastAPI, status
from slowapi.errors import RateLimitExceeded

# Configure logging to show our debug logs
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
# httpx logs the full request URL at INFO, and several outbound calls carry
# secrets in the query string (Threads long-lived-token exchange sends the Meta
# app client_secret + the user access token; Google token verification sends the
# ya29.* token). At INFO those land in the container log in cleartext, forever.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
# The access log's request line carries the path: a /p/ preview or /r/ review
# token is the whole access to it, so it is written as [token].
from app.services.log_sanitizer import CapabilityPathFilter  # noqa: E402

logging.getLogger("uvicorn.access").addFilter(CapabilityPathFilter())


from fastapi.responses import JSONResponse


class UnicodeJSONResponse(JSONResponse):
    """JSONResponse that preserves non-ASCII characters (e.g. Ukrainian, Chinese)."""

    def render(self, content: Any) -> bytes:
        return json.dumps(
            content,
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")

from app.api.routes import (
    assistant_router,
    home_router,
    auth_router,
    auth_x_router,
    profile_router,
    media_router,
    x_data_router,
    connectors_router,
    creator_settings_router,
    mcp_oauth_router,
    notification_preferences_router,
    notifications_router,
    calendar_history_router,
    posts_router,
    posts_session_router,
    publish_tasks_router,
    link_preview_router,
    references_router,
    sessions_router,
    studio_router,
    scheduled_posts_router,
    telegram_router,
)

# Imported from its module rather than the package's re-export list: the
# Settings → MCP routes ship as part of the MCP work, and keeping the import
# beside the mount below is what makes the ordering requirement there readable.
from app.api.routes.networks import router as networks_router
from app.api.routes.connection_slots import router as connection_slots_router
from app.api.routes.connection_publish_prefs import router as connection_publish_prefs_router
from app.api.routes.posts_plan import router as posts_plan_router
from app.api.routes.account_voice import router as account_voice_router
from app.api.routes.mentions import router as mentions_router
from app.api.routes.platform_deletions import router as platform_deletions_router
from app.api.routes.post_repeat import router as post_repeat_router
from app.api.routes.mcp_grants import router as mcp_grants_router
from app.api.routes.api_keys import router as api_keys_router
from app.api.routes.mcp_approvals import router as mcp_approvals_router
from app.api.routes.mcp_uploads import router as mcp_uploads_router
from app.celery_app import celery_app  # noqa: F401  # initializes Celery app (broker config) for shared_task.delay() from FastAPI
from app import edition_parts
from app.config import settings
from app.services import error_reporting
from app.services.llm import direct_routes
from app.middleware.rate_limit import limiter
from app.middleware.security_headers import SecurityHeadersMiddleware

# Unhandled errors go to the edition's error tracker. A broken tracker must not stop the
# app at import time: its traceback goes to stderr (the container log) and the app runs on.
try:
    error_reporting.setup()
except Exception:
    print("Error reporting initialization failed at import time:", file=sys.stderr)
    traceback.print_exc(file=sys.stderr)


def _log_task_exception(task) -> None:
    """asyncio done-callback that logs unhandled exceptions from fire-and-forget tasks.

    Without this, asyncio only emits a "Task exception was never retrieved"
    warning at shutdown — which is logged at WARNING level and doesn't reach
    Analytics. Logging at ERROR with exc_info routes it through the product analytics
    handler like any other backend error.
    """
    if task.cancelled():
        return
    exc = task.exception()
    if exc is None:
        return
    logging.getLogger(__name__).error(
        "Unhandled exception in background task %r",
        getattr(task, "get_name", lambda: "<task>")(),
        exc_info=exc,
    )


# How long one uvicorn worker holds the right to check (and, if needed, set)
# the webhook. With --workers 4 every worker would do it on every boot;
# claiming it in Redis keeps that to one check an hour.
_TELEGRAM_WEBHOOK_CLAIM_KEY = "telegram:webhook_registered"
_TELEGRAM_WEBHOOK_CLAIM_SECONDS = 3600
# sha256 of the (url, secret token, allowed updates) last registered, kept
# without expiry. getWebhookInfo reports the url and allowed updates but never
# the secret token, so a rotated POSTORY_TELEGRAM_WEBHOOK_SECRET under the same
# URL would otherwise never be re-registered — and the route would refuse
# every update. A missing or unreadable digest just means one setWebhook.
_TELEGRAM_WEBHOOK_DIGEST_KEY = "telegram:webhook_registration_sha256"


def _telegram_webhook_digest(url: str, secret_token: str) -> str:
    from app.services import telegram as tg

    raw = "\n".join([url, secret_token, *sorted(tg.WEBHOOK_ALLOWED_UPDATES)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _telegram_webhook_digest_matches(digest: str) -> bool:
    try:
        from app.services.task_redis import get_redis

        return get_redis().get(_TELEGRAM_WEBHOOK_DIGEST_KEY) == digest
    except Exception:
        return False


def _store_telegram_webhook_digest(digest: str) -> None:
    try:
        from app.services.task_redis import get_redis

        get_redis().set(_TELEGRAM_WEBHOOK_DIGEST_KEY, digest)
    except Exception:
        # Costs one redundant setWebhook at a later boot, nothing more.
        logging.getLogger(__name__).warning(
            "Could not store the Telegram webhook digest", exc_info=True
        )


def _claim_telegram_webhook() -> bool:
    """Atomically claim the right to register the Telegram webhook this hour.

    Fails **open** (returns True) when Redis is unreachable: a Redis outage
    during a deploy must not leave the bot without a webhook.
    """
    try:
        from app.services.task_redis import get_redis

        return bool(
            get_redis().set(
                _TELEGRAM_WEBHOOK_CLAIM_KEY,
                "1",
                nx=True,
                ex=_TELEGRAM_WEBHOOK_CLAIM_SECONDS,
            )
        )
    except Exception:
        return True


def _release_telegram_webhook_claim() -> None:
    """Hand the claim back after a check or registration that did not succeed.

    A failed setWebhook does not unregister the bot — Telegram keeps the
    previous registration — so this matters when the URL or config changed:
    the claim is taken *before* the call and lasts an hour, and without the
    release no other worker may register the new webhook for that hour, which
    is every inbound Telegram message going to the old one. Releasing it lets
    the next worker boot retry; they recycle constantly under
    --limit-max-requests, so recovery is minutes, not an hour.
    """
    try:
        from app.services.task_redis import get_redis

        get_redis().delete(_TELEGRAM_WEBHOOK_CLAIM_KEY)
    except Exception:
        # Self-limiting: the key expires on its own within the hour.
        logging.getLogger(__name__).warning(
            "Could not release the Telegram webhook claim", exc_info=True
        )


async def _init_telegram_bot() -> None:
    """Cache bot username and register the webhook (idempotent).

    The username cache is process-local, so this has to run in *every* uvicorn
    worker; it reads the workers' shared Redis copy first and calls getMe only
    on a miss (telegram_link.resolve_bot_username). The webhook registration
    is global, so it runs in one.
    """
    if not settings.postory_telegram_bot_token:
        return
    from app.services import telegram as tg
    from app.services import telegram_link as tg_link

    username = await tg_link.resolve_bot_username()
    if username:
        logging.getLogger(__name__).info("Telegram bot ready: @%s", username)

    base_url = settings.api_public_base_url
    secret_path = settings.postory_telegram_webhook_path
    secret_token = settings.postory_telegram_webhook_secret
    if not (base_url and secret_path and secret_token):
        # ERROR, not warning: "app.main" is outside WARNING_WHITELIST, and this
        # deploy state means every Telegram link and alert silently dies. Fires
        # at most once per worker boot, and only when misconfigured.
        logging.getLogger(__name__).error(
            "Telegram bot configured but webhook env vars are missing — "
            "skipping setWebhook (POSTORY_TELEGRAM_WEBHOOK_SECRET, "
            "POSTORY_TELEGRAM_WEBHOOK_PATH, API_PUBLIC_BASE_URL)."
        )
        return
    if not base_url.lower().startswith("https://"):
        # Telegram takes an HTTPS webhook only ("An HTTPS URL must be provided"):
        # a dev or worktree stack on http://localhost polls nothing and needs no
        # registration, and its refusal is no defect to page anyone with.
        logging.getLogger(__name__).info(
            "Telegram webhook not registered: the public base URL is not HTTPS"
        )
        return
    if not _claim_telegram_webhook():
        return
    log = logging.getLogger(__name__)
    webhook_url = f"{base_url.rstrip('/')}/api/telegram/webhook/{secret_path}"
    digest = _telegram_webhook_digest(webhook_url, secret_token)

    # Read before writing. Every boot after the claim expires used to re-send
    # setWebhook for an unchanged URL (~8-10 calls a day), each exposed to
    # Telegram-side stalls; a ~47 s stall
    # outlasted setWebhook's retries and paged INFRA with an ERROR while the
    # webhook was correct throughout.
    info = await tg.get_webhook_info()
    if isinstance(info, tg.WebhookInfoUnreachable):
        # WARNING, not ERROR ("app.main" is outside WARNING_WHITELIST, so no
        # $exception): Telegram keeps the last registration, so a boot that
        # cannot verify it changes nothing. A wrong webhook is fixed by the next
        # reachable boot (the claim is released for it), and a persistent
        # Telegram outage still reaches INFRA through telegram_send's
        # sendMessage ERRORs.
        log.warning(
            "Telegram webhook not verified at boot (getWebhookInfo unreachable: "
            "%s); claim released, the next worker boot retries",
            info.reason,
        )
        _release_telegram_webhook_claim()
        return
    if isinstance(info, tg.WebhookInfoRejected):
        # Already an ERROR from get_webhook_info: a refusal (e.g. a revoked
        # token) is a real defect.
        _release_telegram_webhook_claim()
        return
    if tg.webhook_registered(info, webhook_url) and _telegram_webhook_digest_matches(
        digest
    ):
        log.info("Telegram webhook already registered")
        return
    if not await tg.set_webhook(webhook_url, secret_token=secret_token):
        _release_telegram_webhook_claim()
        return
    _store_telegram_webhook_digest(digest)


# The MCP sub-app (mounted at /mcp below). Built at module level so its
# lifespan can be composed into ours — a plain app.mount() never runs a
# sub-app's lifespan, and without it the streamable-HTTP session manager is
# not started and every MCP request 500s.
from app.mcp.server import auth_provider as mcp_auth_provider  # noqa: E402
from app.mcp.server import build_mcp_http_app  # noqa: E402
from app.mcp.resource_paths import install_mcp_routes  # noqa: E402

mcp_app = build_mcp_http_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler.

    Deliberately holds no periodic loops. The media sweep and the OAuth-token /
    profile sweep both live on Celery Beat now (`app.tasks.media_cleanup`,
    `app.tasks.token_refresh`): a loop here restarts its timer on every deploy,
    and — the reason it blocked `--workers 4` — every uvicorn worker would run
    its own copy, racing over single-use refresh tokens.
    """
    import asyncio
    import importlib

    import anyio

    async with mcp_app.lifespan(mcp_app):
        print(f"Starting {settings.app_name} v{settings.app_version}")
        print(f"Environment: {settings.environment}")
        print(f"Debug mode: {settings.debug}")
        # What the model routes load lazily, before this worker serves, off the loop
        # (`direct_routes.PRELOAD_MODULES`: a first call paid its import on the loop).
        for module in direct_routes.PRELOAD_MODULES:
            await anyio.to_thread.run_sync(importlib.import_module, module)
        # Fire-and-forget — don't block startup if Telegram is slow.
        telegram_init_task = asyncio.create_task(_init_telegram_bot())
        telegram_init_task.add_done_callback(_log_task_exception)
        yield
        error_reporting.shutdown()
        print(f"Shutting down {settings.app_name}")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Postory API - Backend service",
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
    default_response_class=UnicodeJSONResponse,
    lifespan=lifespan,
)

# Rate limiting
app.state.limiter = limiter


def rate_limit_exceeded_handler(request, exc: RateLimitExceeded):
    """429 in the shape every other error has — ``{"detail": "<message>"}``.

    slowapi's default answers ``{"error": ...}``, which the front's ApiError (it reads
    ``.detail``) showed as raw JSON. No Retry-After or X-RateLimit-* header is sent:
    the limiter is built without ``headers_enabled``, so ``_inject_headers`` is a
    no-op today — it is called only so the headers appear if that is ever turned on.
    The detail is English; the front maps a 429 to its own catalogue line. The body
    also carries ``code: "rate_limited"`` and, when the limiter's storage answers,
    ``retry_after`` — whole seconds until the window frees a request — so a client
    can say when to try again (the AI image dialog: "try again at HH:MM").
    """
    current = getattr(request.state, "view_rate_limit", None)
    content: dict = {
        "detail": f"Rate limit exceeded ({exc.detail}). Please wait and try again.",
        "code": "rate_limited",
    }
    retry_after = _rate_limit_retry_after(request.app.state.limiter, current)
    if retry_after is not None:
        content["retry_after"] = retry_after
    response = JSONResponse(status_code=429, content=content)
    return request.app.state.limiter._inject_headers(response, current)


def _rate_limit_retry_after(limiter_, current) -> int | None:
    """Seconds until the hit limit's window lets one more request in, or None."""
    if current is None:
        return None
    try:
        reset_at, _remaining = limiter_.limiter.get_window_stats(current[0], *current[1])
    except Exception:
        return None
    return max(1, math.ceil(reset_at - time.time()))


app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)

# Daily caps on RFC 7591 dynamic client registration — the one unauthenticated
# endpoint on the MCP surface that writes a row per call (see the middleware's
# own docstring for why it is not a @limiter.limit).
#
# Added FIRST, i.e. INNERMOST: its 429 then travels back out through the
# security-header and both CORS middlewares, so a browser-based MCP client can
# actually read the status instead of seeing an opaque network error. A browser
# preflight never reaches it (the CORS layers outside short-circuit OPTIONS,
# and this middleware ignores anything that is not a POST to /register).
from app.middleware.mcp_register_throttle import (  # noqa: E402
    McpRegisterThrottleMiddleware,
)

app.add_middleware(McpRegisterThrottleMiddleware)

# A public API request refused before its operation ran (a bad body, an unknown
# path) gets its call rows here; the rest are written by `mcp/guard.py`.
from app.middleware.api_refusal_log import ApiRefusalLogMiddleware  # noqa: E402

app.add_middleware(ApiRefusalLogMiddleware)

# Security headers (added before CORS so it runs after CORS in the response chain)
app.add_middleware(SecurityHeadersMiddleware)
for _middleware in edition_parts.middleware():
    app.add_middleware(_middleware)

# Configure CORS (add localhost origins only in debug/development mode)
_cors_origins = list(settings.allowed_origins)
if settings.debug:
    _cors_origins += ["http://localhost:5550", "http://localhost:3000"]
    if settings.ngrok_domain:
        _cors_origins.append(f"https://{settings.ngrok_domain}")

# One CORS layer: the credentialed, allowlisted policy below for the web app;
# the public /api/v1 routes (x-postory-operation) answer `*` with no
# credentials instead (middleware/public_api_cors.py).
from app.middleware.public_api_cors import AppCORSMiddleware  # noqa: E402

app.add_middleware(
    AppCORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    # X-Visitor-Id carries an anonymous visitor's throttling identity; an
    # edition adds its own headers. Needed here because the frontend calls the
    # API cross-origin in development (:5550 → :5551); in production one
    # origin serves both and CORS never engages.
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Visitor-Id",
        "X-Attribution",
        *edition_parts.CORS_HEADERS,
    ],
)

# Wildcard (credential-less) CORS for the MCP surface only — MCP clients call
# /mcp, /mcp/* and the root /.well-known/oauth-* documents from arbitrary
# origins. Added after AppCORSMiddleware so it runs OUTSIDE it; allowlisted
# origins fall through to the credentialed middleware (see mcp_cors.py).
from app.middleware.mcp_cors import McpWildcardCORSMiddleware  # noqa: E402

app.add_middleware(McpWildcardCORSMiddleware, allowlisted_origins=_cors_origins)

# Trusted host protection (production only)
if not settings.debug:
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    app.add_middleware(
        TrustedHostMiddleware,
        # "back" is the Docker service name, reachable only from inside
        # postory-network. The frontend's SSR fetches target it directly
        # (API_URL=http://back:5551) instead of looping back out through the
        # public proxy, which costs tens of milliseconds per call and puts every
        # server render into one proxy-side client. Without it
        # those requests arrive as `Host: back:5551` and get a 400, which takes
        # every server-rendered page down with a 500.
        #
        # This does not widen the external surface the middleware exists to
        # guard: the name does not resolve in public DNS, and the public proxy
        # answers only the site's own address.
        allowed_hosts=[*settings.allowed_hosts(), "back", "back:5551"],
    )


_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


@app.middleware("http")
async def request_id_middleware(request, call_next):
    """Assign a per-request id, expose it on request.state and as a contextvar,
    and echo it back in the x-request-id response header.

    Picks up an inbound x-request-id header if one is present (useful when a
    reverse proxy / sibling service already issued one) — otherwise generates
    a fresh UUID. The id is included as a `request_id` property on every
    analytics event emitted during the request.
    """
    rid = request.headers.get("x-request-id") or ""
    if not _REQUEST_ID_RE.fullmatch(rid):  # anyone may send one, and it is written to logs, events and the answer
        rid = uuid.uuid4().hex
    request.state.request_id = rid
    # Receipt time, for a route that reports how long it took to reach its work
    # (the post assistant's `edit_pre_model_ms`).
    request.state.received_at = time.perf_counter()
    token = request_id_var.set(rid)
    from app.services.llm.local_ai_access import bind, reset
    permissions_token = bind(None)
    try:
        response = await call_next(request)
    finally:
        reset(permissions_token)
        request_id_var.reset(token)
    response.headers["x-request-id"] = rid
    return response


# Outermost app middleware: a client that hung up mid-body is an INFO line, not
# an unhandled 500 (see the middleware's docstring; INFRA app-back-47f012fe).
from app.middleware.client_disconnect import ClientDisconnectMiddleware  # noqa: E402

app.add_middleware(ClientDisconnectMiddleware)


# Register routers
app.include_router(auth_router, prefix="/api")
app.include_router(auth_x_router, prefix="/api")
app.include_router(profile_router, prefix="/api")
app.include_router(assistant_router, prefix="/api")
app.include_router(x_data_router, prefix="/api")
# Public Bluesky OAuth client metadata (no auth) — client_id URL
from fastapi import APIRouter as _APIRouter
_bluesky_oauth = _APIRouter(tags=["Bluesky OAuth"])

@_bluesky_oauth.get("/oauth/bluesky/client-metadata.json")
async def bluesky_client_metadata():
    from app.services.bluesky_connector import client_metadata_document
    return client_metadata_document()

@_bluesky_oauth.get("/oauth/bluesky/jwks.json")
async def bluesky_jwks():
    from app.services.bluesky_connector import jwks_document
    return jwks_document()

app.include_router(_bluesky_oauth, prefix="/api")

app.include_router(connectors_router, prefix="/api")
app.include_router(connection_slots_router, prefix="/api")
app.include_router(account_voice_router, prefix="/api")  # "Refresh writing profile"
app.include_router(mentions_router, prefix="/api")  # @-mention search
app.include_router(connection_publish_prefs_router, prefix="/api")  # an account's finisher
app.include_router(creator_settings_router, prefix="/api")
app.include_router(posts_router, prefix="/api")
# Same /posts prefix as posts_router — the session-shaped handlers were split out
# of that module and none of their paths collide with its {post_id}
# patterns (a single segment vs. two).
app.include_router(posts_session_router, prefix="/api")
app.include_router(media_router, prefix="/api")
# The media library: /api/media-library and
# /api/posts/{post_id}/media/from-library.
from app.api.routes.media_library import router as media_library_router  # noqa: E402
app.include_router(media_library_router, prefix="/api")
from app.api.routes.media_backdrops import router as media_backdrops_router  # noqa: E402
app.include_router(media_backdrops_router, prefix="/api")
# Photos in the Studio chat: upload, confirm, delete.
from app.api.routes.chat_attachments import router as chat_attachments_router  # noqa: E402
app.include_router(chat_attachments_router, prefix="/api")
# Chat photos and the library: from-library, save-to-library.
from app.api.routes.chat_attachments_library import router as chat_attachments_library_router  # noqa: E402
app.include_router(chat_attachments_library_router, prefix="/api")
app.include_router(link_preview_router, prefix="/api")
app.include_router(posts_plan_router, prefix="/api")  # a post's delivery plan
# Skills: saved instructions, by /slug or auto-applied.
from app.api.routes.skills import router as skills_router  # noqa: E402
app.include_router(skills_router, prefix="/api")
# Elements: saved texts and images, by @slug.
from app.api.routes.elements import router as elements_router  # noqa: E402
app.include_router(elements_router, prefix="/api")
# Settings → Connectors: the agent as an MCP client.
from app.api.routes.tool_connectors import router as tool_connectors_router  # noqa: E402
app.include_router(tool_connectors_router, prefix="/api")
# Its broker: the agent-worker's HMAC-signed calls, at /internal (never /api, out of
# the schema; the public proxy never forwards /internal/ to the API).
from app.api.routes.tool_connectors_internal import router as tool_connectors_internal_router  # noqa: E402
app.include_router(tool_connectors_internal_router)
# The chat's calls to a user's network, for the keyless agent-worker (same signature, same /internal).
from app.api.routes.agent_network_internal import router as agent_network_internal_router  # noqa: E402
app.include_router(agent_network_internal_router)
app.include_router(references_router, prefix="/api")
# Development only (404 elsewhere): the app's sign-in to the local AI subscriptions.
from app.api.routes.local_ai import router as local_ai_router  # noqa: E402
app.include_router(local_ai_router, prefix="/api")
app.include_router(networks_router, prefix="/api")  # network registry
app.include_router(platform_deletions_router, prefix="/api")  # delete from platform, web only
app.include_router(post_repeat_router, prefix="/api")  # repeating posts, web only
app.include_router(publish_tasks_router, prefix="/api")
app.include_router(scheduled_posts_router, prefix="/api")
app.include_router(telegram_router, prefix="/api")
app.include_router(notification_preferences_router, prefix="/api")
app.include_router(notifications_router, prefix="/api")
app.include_router(sessions_router, prefix="/api")
app.include_router(studio_router, prefix="/api")
app.include_router(home_router, prefix="/api")
# The /analytics page: one account's overview over the metric history.
from app.api.routes.analytics import router as analytics_router  # noqa: E402
app.include_router(analytics_router, prefix="/api")
# Post labels: the user's labels and a post's labels.
from app.api.routes.post_labels import router as post_labels_router  # noqa: E402
app.include_router(post_labels_router, prefix="/api")
# Sets: saved starting points for a new post.
from app.api.routes.post_sets import router as post_sets_router  # noqa: E402
app.include_router(post_sets_router, prefix="/api")
# The Planner -> Calendar rename keeps the old API prefix mounted for one
# release: back swaps ~2 min before
# front, and an already-loaded tab keeps calling /api/v1/planner until it
# reloads. `include_in_schema=False` keeps openapi.json (and the generated FE
# types) on the canonical path only. Retire once the access log shows zero hits for 48h.
app.include_router(calendar_history_router, prefix="/api/v1/calendar")
app.include_router(
    calendar_history_router, prefix="/api/v1/planner", include_in_schema=False
)
from app.api.routes.meta_callbacks import router as meta_callbacks_router  # noqa: E402
app.include_router(meta_callbacks_router, prefix="/api")  # Meta deauthorize + data deletion
app.include_router(mcp_oauth_router, prefix="/api")
# Settings → MCP (connected AI apps) and delivery approvals. The internal REST
# API stays under /api/mcp/*; the MCP server itself moved to /mcp,
# so nothing mounted overlaps these prefixes any more and nothing else answers
# under /api/mcp (clean cut).
app.include_router(mcp_grants_router, prefix="/api")
app.include_router(api_keys_router, prefix="/api")  # AI apps → API keys
from app.api.routes.webhooks import router as webhooks_router  # noqa: E402
app.include_router(webhooks_router, prefix="/api")  # AI apps → Webhooks
from app.api.routes.feeds import router as feeds_router  # noqa: E402
app.include_router(feeds_router, prefix="/api")  # Settings → Feeds: RSS to Studio drafts
from app.api.routes.images import router as images_router  # noqa: E402
app.include_router(images_router, prefix="/api")  # AI images: the composer and Studio dialog
from app.api.routes.videos import router as videos_router  # noqa: E402
app.include_router(videos_router, prefix="/api")  # AI videos
# The public API: pst_ keys per route, never on the /api/v1 prefix.
from app.api.routes.v1 import router as public_v1_router  # noqa: E402
app.include_router(public_v1_router, prefix="/api")
# Its unmatched paths and methods answer problem+json; elsewhere FastAPI's own.
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402
from app.api.v1_invoke import http_exception_handler as v1_http_exception_handler  # noqa: E402
app.add_exception_handler(StarletteHTTPException, v1_http_exception_handler)
app.include_router(mcp_approvals_router, prefix="/api")
# The upload card's own API: token-authorised, called cross-origin
# from the AI host's card iframe (middleware/mcp_cors.py).
app.include_router(mcp_uploads_router, prefix="/api")
# Public post preview links: the owner's controls, and the
# token-only public read behind /p/<token>.
from app.api.routes.post_share_links import router as post_share_links_router  # noqa: E402
from app.api.routes.public_share import router as public_share_router  # noqa: E402
app.include_router(post_share_links_router, prefix="/api")
app.include_router(public_share_router, prefix="/api")
# Public chats: the owner's controls, and the token-only public
# read behind /share/<token>.
from app.api.routes.chat_share_links import router as chat_share_links_router  # noqa: E402
from app.api.routes.public_chat import router as public_chat_router  # noqa: E402
app.include_router(chat_share_links_router, prefix="/api")
app.include_router(public_chat_router, prefix="/api")
# Client review of a draft: the owner's controls and the
# token-only client side behind /r/<token>.
from app.api.routes.post_review import router as post_review_router  # noqa: E402
from app.api.routes.public_review import router as public_review_router  # noqa: E402
app.include_router(post_review_router, prefix="/api")
app.include_router(public_review_router, prefix="/api")

# The edition's own routes, after the core's (the first matching route answers).
edition_parts.install_routes(app)

# MCP server (app/mcp). Auth is its own OAuth provider / JWT verifier —
# deliberately not get_current_user (see app/mcp/auth.py). Lifespan is
# composed above. This mounts the sub-app at /mcp AND /mcp/ (no 307 between
# them), sends a browser opening /mcp to the public /features/mcp page and
# /mcp/connect or /mcp/approve to the frontend's /ai-apps pages, serves the
# Server Card (app/mcp/server_card.py), and adds the root RFC 8414/9728
# discovery documents for both spellings — the 401 points there, while the
# OAuth endpoints sit inside the sub-app (app/mcp/resource_paths.py).
install_mcp_routes(app, mcp_app, mcp_auth_provider)

# Liveness, and deliberately nothing else: no version, environment or timestamp,
# so an unauthenticated caller cannot fingerprint the server. Callers read the
# status code only.
#
# No docstring below, on purpose: FastAPI copies it into the OpenAPI operation
# description, which is a committed contract snapshot.
@app.get("/health", status_code=status.HTTP_200_OK, tags=["Health"])
async def health_check() -> dict[str, Any]:
    return {"status": "healthy"}


# Same as /health: no app name, version or debug flag to an unauthenticated GET.
# The response is annotated `dict[str, str]`, so the schema is unchanged.
@app.get("/", status_code=status.HTTP_200_OK, tags=["Root"])
async def root() -> dict[str, str]:
    return {"status": "ok"}


from app.services.credit_refusal_events import capture_credit_spend_refused
from app.services.plan_limits import FeatureLocked, LimitExceeded, SubscriptionRequired


@app.exception_handler(SubscriptionRequired)
async def subscription_required_handler(request, exc: SubscriptionRequired) -> JSONResponse:
    """Read-only (lapsed) account attempted a write → 403 with a "pick a plan" payload."""
    return JSONResponse(status_code=exc.http_status, content={"detail": exc.to_dict()})


@app.exception_handler(LimitExceeded)
async def limit_exceeded_handler(request, exc: LimitExceeded) -> JSONResponse:
    """Plan metered-cap reached → 429 with structured detail for the FE dialog."""
    capture_credit_spend_refused(request, exc)  # CreditShortfall only; never raises
    return JSONResponse(status_code=exc.http_status, content={"detail": exc.to_dict()})


@app.exception_handler(FeatureLocked)
async def feature_locked_handler(request, exc: FeatureLocked) -> JSONResponse:
    """Plan-gated feature unavailable → 403 with structured detail."""
    return JSONResponse(status_code=exc.http_status, content={"detail": exc.to_dict()})


from app.services.coded_http_error import CodedHTTPException


from fastapi.encoders import jsonable_encoder  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402


class _EscapingJSONResponse(JSONResponse):
    """UTF-8 as usual; ASCII escapes when the content holds a lone surrogate
    (valid in JSON text, not in UTF-8), which a 422 echoes as its input."""

    def render(self, content: Any) -> bytes:
        try:
            return super().render(content)
        except UnicodeEncodeError:
            return json.dumps(content, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()


def _json_safe_float(value: float) -> float | str:
    if math.isfinite(value):
        return value
    return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")


#: Routes whose bodies carry a secret (an API key, an OAuth code or state): their
#: 422 never echoes the sent value (``input``) or what it was checked against (``ctx``).
_NO_ECHO_PREFIXES = ("/api/tool-connectors/", "/api/local-ai/ollama")


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's own 422 body. Its default rendering raised on two echoes of
    the input and answered 500: a lone surrogate and raw body
    bytes that are not UTF-8, e.g. a multipart binary file sent to a JSON route
    (decoded with U+FFFD replacements), and a NaN or
    ±Infinity, which Python's json parser accepts and strict JSON cannot carry
    (echoed as the string "NaN", "Infinity" or "-Infinity").
    Only those echoes: a surrogate a field's validation lets through (a post's
    content) still fails later, outside this handler."""
    raw = exc.errors()
    if request.url.path.startswith(_NO_ECHO_PREFIXES):
        raw = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in raw]
    errors = jsonable_encoder(raw, custom_encoder={
        bytes: lambda b: b.decode("utf-8", "replace"),
        float: _json_safe_float,
    })
    return _EscapingJSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(CodedHTTPException)
async def coded_http_exception_handler(request, exc: CodedHTTPException) -> JSONResponse:
    """A refusal with a machine code → ``{"detail", "code", ...fields}``; ``detail`` unchanged."""
    return JSONResponse(status_code=exc.status_code, content=exc.body(), headers=exc.headers)


from app.services.llm.local_ai import SourceValidationError


@app.exception_handler(SourceValidationError)
async def source_validation_handler(request, exc):
    return await coded_http_exception_handler(request, CodedHTTPException(422, str(exc), code=exc.code))


from app.services.llm.local_ai import SubscriptionError  # noqa: E402


@app.exception_handler(SubscriptionError)
async def subscription_refusal_handler(request, exc):
    """A local provider that cannot answer, met before a turn is queued (a model chosen in a new or an existing
    chat): its own line, never a 500; 503, as the post assistant and the public API answer the same refusal. A
    turn's own refusal ends that turn in the worker, as before."""
    return await coded_http_exception_handler(request, CodedHTTPException(
        503, exc.user_message, code="local_subscription_refused", fields={"provider": exc.provider}))


@app.exception_handler(Exception)
async def global_exception_handler(request, exc: Exception) -> JSONResponse:
    """Catches all unhandled exceptions and returns 500.

    The product analytics logging handler automatically captures this via logger.error().
    """
    # Log to stderr (appears in docker logs) + product analytics (via logging handler)
    # Extra fields are picked up by AnalyticsErrorHandler for richer context
    user_id = None
    if hasattr(request.state, "user_id"):
        user_id = str(request.state.user_id)
    request_id = getattr(request.state, "request_id", None)
    # The interpolated message goes to product analytics verbatim, and a DB error's str()
    # carries the bound row values (emails, post bodies, prompts). Redact it —
    # the untouched `exc_info` traceback below still shows everything on stderr,
    # so local debugging of a constraint violation is unaffected.
    from app.middleware.security_headers import PRIVATE_HEADERS, is_private_path
    from app.services.log_sanitizer import redact_capability_paths, sanitize_error_text

    # A /p/ or /r/ token is the whole access to it: never in a log line.
    path = redact_capability_paths(request.url.path)
    logging.getLogger(__name__).error(
        "Unhandled exception: %s %s - %s",
        request.method,
        path,
        sanitize_error_text(f"{type(exc).__name__}: {exc}"),
        exc_info=exc,
        extra={
            "endpoint": path,
            "method": request.method,
            "user_id": user_id,
            "request_id": request_id,
        },
    )

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "Internal server error",
            "message": str(exc) if settings.debug else "An unexpected error occurred",
        },
        # The outermost handler: the security-header middleware never sees it.
        headers=PRIVATE_HEADERS if is_private_path(request.url.path) else None,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
    )
