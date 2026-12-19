"""respx helpers for the outbound HTTP boundary.

Every third party Postory talks to goes out over ``httpx`` (see §0.5 of
````), so one mechanism covers all of them:
``respx`` intercepts at the httpx **transport** layer, which means the real client
construction, headers, retry loops, status handling and JSON parsing in
``app/services/*`` still execute — only the socket is replaced.

Usage::

    def test_threads_profile(mock_http):
        mock_threads_graph(mock_http, "/v1.0/me", {"id": "1", "username": "janet"})
        ...

    async def test_pagination(mock_http):
        route = mock_threads_graph(mock_http, "/v1.0/me/threads", {"data": []})
        route.mock(side_effect=[                      # escape hatch for sequences
            httpx.Response(200, json={"data": [...], "paging": {"next": "..."}}),
            httpx.Response(200, json={"data": []}),
        ])

Every builder returns the ``respx.Route`` it registered, so the test can assert on
``route.called`` / ``route.call_count`` / ``route.calls.last.request`` and can swap in a
``side_effect`` (a list of responses, or an exception class) for retry and pagination cases.

CAVEAT — Starlette TestClient traffic is NOT intercepted (verified 2026-07-22, respx 0.22.0,
httpx 0.28.1)
-------------------------------------------------------------------------------------------
respx's default mocker patches **httpcore**'s connection pools. Starlette's ``TestClient``
drives the app through ``httpx.ASGITransport``, which never reaches httpcore, so requests the
``client`` fixture makes into the app pass straight through untouched, even with
``assert_all_mocked=True`` active. That is exactly what we want:

* ``client.get("/api/...")`` works normally inside ``mock_http`` — no route needed for it;
* an ``httpx`` call the *app code* makes while handling that request DOES hit httpcore and IS
  intercepted, so it must be routed or the test fails naming the URL.

The corollary is that this fixture can never be used to fake the app's own endpoints; route
only real external hosts. If a future respx release moves to patching
``httpx.Client._transport_for_url``, TestClient traffic would start being intercepted and this
assumption breaks — the symptom is ``AllMockedAssertionError`` for a ``http://testserver/...``
URL.

Retry loops sleep for real
--------------------------
``OpenRouterClient._backoff`` and the X readers' retry helpers call
``asyncio.sleep`` between attempts. Mock a *terminal* status (200, or a 4xx the caller does not
retry) unless the retry is the subject; when it is, patch ``asyncio.sleep`` in that module.

This module deliberately keeps ``app.*`` imports inside function bodies so it stays cheap to
import and never pulls in app config at collection time. The ``mock_http`` fixture is not
autouse — register it where it is needed::

    # tests/conftest.py
    from tests.support.fakes.http import mock_http  # noqa: F401
"""

from __future__ import annotations

import json as _json
from typing import Any, Iterator, Literal, Mapping, Optional
from urllib.parse import urlparse

import httpx
import pytest
import respx

__all__ = [
    # fixture
    "mock_http",
    # hosts
    "BLUESKY_APPVIEW_HOST",
    "BLUESKY_ENTRYWAY_HOST",
    "LINKEDIN_API_HOST",
    "LINKEDIN_OAUTH_HOST",
    "TELEGRAM_HOST",
    "THREADS_GRAPH_HOST",
    "X_API_HOST",
    # route builders, one per host
    "mock_bluesky",
    "mock_bluesky_appview",
    "mock_linkedin",
    "mock_openrouter",
    "mock_telegram",
    "mock_threads_graph",
    "mock_x_api",
    # low-level
    "mock_json",
]


HttpMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]

# --------------------------------------------------------------------------- #
# Hosts. Grepped out of app/services — every one of these is a real
# base URL some module builds a request against.
# --------------------------------------------------------------------------- #

#: ``app/services/telegram.py`` (getMe / setWebhook / sendMessage).
TELEGRAM_HOST = "api.telegram.org"

#: Threads Graph API — ``services/connectors/`` (OAuth + publish + fetch),
#: ``threads_insights.py``, ``profile_refresh.py``, ``token_refresh.py``.
THREADS_GRAPH_HOST = "graph.threads.net"

#: X API v2 — ``x_connector.py`` (users/me, tweets, media upload, oauth2/token),
#: ``token_refresh.py``.
X_API_HOST = "api.x.com"

#: LinkedIn REST — ``linkedin_connector.py`` (rest/posts, rest/images, rest/videos,
#: v2/userinfo), ``profile_refresh.py``.
LINKEDIN_API_HOST = "api.linkedin.com"

#: LinkedIn OAuth token exchange lives on the www host, not the API host —
#: ``linkedin_connector.LINKEDIN_TOKEN_URL``, ``token_refresh.LINKEDIN_TOKEN_URL``.
LINKEDIN_OAUTH_HOST = "www.linkedin.com"

#: Bluesky entryway / default OAuth authorization server —
#: ``bluesky/connect_flow.DEFAULT_AUTH_SERVER``. Self-hosted PDS hosts are resolved at
#: runtime; pass ``host=`` for those.
BLUESKY_ENTRYWAY_HOST = "bsky.social"

#: Bluesky public AppView (no auth) — ``bluesky/feed.BSKY_PUBLIC_API``.
BLUESKY_APPVIEW_HOST = "public.api.bsky.app"



# --------------------------------------------------------------------------- #
# Fixture
# --------------------------------------------------------------------------- #


@pytest.fixture()
def mock_http() -> Iterator[respx.MockRouter]:
    """Intercept all outbound httpx traffic for the duration of one test.

    ``assert_all_mocked=True`` turns an unrouted outbound request into an immediate
    ``respx.models.AllMockedAssertionError`` naming the offending URL, instead of a
    30-second timeout against a real third party — that is the guard that keeps the suite
    off the network.

    ``assert_all_called=False`` because a route registered for a branch the test does not
    take (a retry that never happens, an insights call skipped for a post with no metrics)
    is normal arrangement, not a failure. Assert on ``route.called`` when the call itself
    is the thing under test.

    Yields the router so tests can register extra routes inline
    (``mock_http.get("https://...").respond(500)``) or inspect ``mock_http.calls``.

    Does NOT intercept Starlette ``TestClient`` requests into the app — see the module
    docstring.
    """
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


# --------------------------------------------------------------------------- #
# Low-level builder
# --------------------------------------------------------------------------- #


def mock_json(
    router: respx.MockRouter,
    *,
    host: str,
    path: Optional[str] = None,
    path_regex: Optional[str] = None,
    method: HttpMethod = "GET",
    json: Any = None,
    text: Optional[str] = None,
    content: Optional[bytes] = None,
    status_code: int = 200,
    headers: Optional[Mapping[str, str]] = None,
    name: Optional[str] = None,
) -> respx.Route:
    """Register one canned response on ``host``. Scheme is pinned to https.

    Matching ignores the query string, so a route for ``/v1.0/me`` also serves
    ``/v1.0/me?fields=id,username``. Pass ``params=`` on the returned route (or build the
    route by hand off ``router``) when the query itself is what the test pins.
    """
    if (path is None) == (path_regex is None):
        raise ValueError("pass exactly one of path= or path_regex=")

    kwargs: dict[str, Any] = {"method": method, "scheme": "https", "host": host}
    if path is not None:
        kwargs["path"] = path if path.startswith("/") else f"/{path}"
    else:
        kwargs["path__regex"] = path_regex

    body: dict[str, Any] = {}
    if json is not None:
        body["json"] = json
    if text is not None:
        body["text"] = text
    if content is not None:
        body["content"] = content
    if headers:
        body["headers"] = dict(headers)

    route = router.route(name=name, **kwargs)
    return route.mock(return_value=httpx.Response(status_code, **body))


# --------------------------------------------------------------------------- #
# Per-host builders
# --------------------------------------------------------------------------- #


def mock_threads_graph(
    router: respx.MockRouter,
    path: str,
    json: Any = None,
    *,
    method: HttpMethod = "GET",
    status_code: int = 200,
) -> respx.Route:
    """Canned ``graph.threads.net`` response.

    ``path`` includes the API version where the caller uses one: ``/v1.0/me``,
    ``/v1.0/me/threads``, ``/v1.0/{post_id}/insights`` — but the OAuth endpoints sit at the
    root (``/oauth/access_token``, ``/access_token``, ``/refresh_access_token``).
    """
    return mock_json(
        router,
        host=THREADS_GRAPH_HOST,
        path=path,
        method=method,
        json=json,
        status_code=status_code,
    )


def mock_x_api(
    router: respx.MockRouter,
    path: str,
    json: Any = None,
    *,
    method: HttpMethod = "GET",
    status_code: int = 200,
) -> respx.Route:
    """Canned ``api.x.com`` response. ``path`` carries the ``/2`` prefix the callers build:
    ``/2/users/me``, ``/2/tweets``, ``/2/oauth2/token``, ``/2/media/upload/initialize``.
    """
    return mock_json(
        router,
        host=X_API_HOST,
        path=path,
        method=method,
        json=json,
        status_code=status_code,
    )


def mock_telegram(
    router: respx.MockRouter,
    api_method: str,
    json: Any = None,
    *,
    method: HttpMethod = "POST",
    status_code: int = 200,
) -> respx.Route:
    """Canned Bot API response for one method, e.g. ``mock_telegram(mock_http, "sendMessage")``.

    Matches ``/bot<any token>/<api_method>`` so the test never has to know which token
    ``settings.postory_telegram_bot_token`` holds. ``getMe`` is a GET; ``setWebhook`` and
    ``sendMessage`` are POSTs (the default). Defaults to Telegram's ``{"ok": true}``
    envelope, which is what ``telegram.py`` inspects.
    """
    return mock_json(
        router,
        host=TELEGRAM_HOST,
        path_regex=rf"^/bot[^/]+/{api_method}$",
        method=method,
        json={"ok": True} if json is None else json,
        status_code=status_code,
    )


def mock_openrouter(
    router: respx.MockRouter,
    content: Any = None,
    *,
    status_code: int = 200,
    model: str = "test/model",
    prompt_tokens: int = 10,
    completion_tokens: int = 20,
    finish_reason: str = "stop",
    json: Any = None,
) -> respx.Route:
    """Canned ``POST {openrouter_base_url}/chat/completions``.

    ``content`` is the assistant message body. A dict/list is JSON-encoded because
    ``OpenRouterClient._parse_content`` runs ``json.loads`` on it — schema'd calls must
    yield an object or the client retries. A ``str`` is passed through verbatim (the roast
    narrative and other free-text purposes return prose).

    Pass ``json=`` instead to control the whole envelope (error bodies with
    ``error.metadata.provider_name`` for the provider-exclusion retry path).

    Note this fakes the *transport*, so the client's retry, backoff, usage tracking and
    Product analytics ``llm_call`` capture all still run. For everything that is not a test of the
    client itself, fake at the seam (``FakeOpenRouterClient``) instead — it is faster and
    does not sleep.
    """
    from app.config import settings

    base = urlparse(str(settings.openrouter_base_url).rstrip("/"))
    if json is None:
        if content is None:
            content = {}
        body = content if isinstance(content, str) else _json.dumps(content)
        json = {
            "id": "gen-test",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {"role": "assistant", "content": body},
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
    return mock_json(
        router,
        host=base.hostname or "openrouter.ai",
        path=f"{base.path}/chat/completions",
        method="POST",
        json=json,
        status_code=status_code,
    )


def mock_linkedin(
    router: respx.MockRouter,
    path: str,
    json: Any = None,
    *,
    method: HttpMethod = "GET",
    status_code: int = 200,
    host: str = LINKEDIN_API_HOST,
    headers: Optional[Mapping[str, str]] = None,
) -> respx.Route:
    """Canned LinkedIn response.

    Defaults to ``api.linkedin.com`` (``/rest/posts``, ``/rest/images``, ``/rest/videos``,
    ``/v2/userinfo``). The OAuth token exchange lives on a different host — pass
    ``host=LINKEDIN_OAUTH_HOST`` for ``/oauth/v2/accessToken``.

    The image/video upload flows read the created URN out of a response **header**
    (``x-restli-id``) as well as the body; pass ``headers=`` for those.

    For the connector's own tests (connect, publish, delete), which call the service
    functions directly.
    """
    return mock_json(
        router,
        host=host,
        path=path,
        method=method,
        json=json,
        status_code=status_code,
        headers=headers,
    )


def mock_bluesky(
    router: respx.MockRouter,
    path: str,
    json: Any = None,
    *,
    method: HttpMethod = "GET",
    status_code: int = 200,
    host: str = BLUESKY_ENTRYWAY_HOST,
) -> respx.Route:
    """Canned response from a Bluesky auth server / PDS.

    Defaults to the ``bsky.social`` entryway used for OAuth discovery
    (``/.well-known/oauth-protected-resource``, ``/.well-known/oauth-authorization-server``,
    PAR and token endpoints). Pass ``host=`` for a self-hosted PDS or for
    ``plc.directory`` identity lookups.

    These calls go through ``bluesky/security.hardened_http``, a **sync** ``httpx.Client``
    with an SSRF guard: ``DnsPin`` rejects the URL before the request is ever made, so a route on a private/unresolvable host is never reached. Use real public
    hostnames in tests.
    """
    return mock_json(
        router,
        host=host,
        path=path,
        method=method,
        json=json,
        status_code=status_code,
    )


def mock_bluesky_appview(
    router: respx.MockRouter,
    nsid: str,
    json: Any = None,
    *,
    status_code: int = 200,
) -> respx.Route:
    """Canned public AppView (``public.api.bsky.app``) XRPC response, no auth.

    ``nsid`` is the lexicon method ``bluesky/feed.py`` calls, e.g.
    ``app.bsky.actor.getProfile`` or ``app.bsky.feed.getAuthorFeed``. The bare NSID and the
    full ``/xrpc/...`` path are both accepted.
    """
    path = nsid if nsid.startswith("/xrpc/") else f"/xrpc/{nsid.lstrip('/')}"
    return mock_json(
        router,
        host=BLUESKY_APPVIEW_HOST,
        path=path,
        method="GET",
        json=json,
        status_code=status_code,
    )
