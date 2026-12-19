"""TTL memoisation of the AS discovery document (``oauth.fetch_authserver_meta``).

Split from ``test_oauth.py`` to keep each file focused. The Beat sweep rotates
every Bluesky connection every 30 min and each rotation used to re-fetch
``/.well-known/oauth-authorization-server`` before the token POST. The cache removes
that GET — but it must remove *only* the GET: the SSRF check still runs on every call,
nothing is cached unless it passed ``is_valid_authserver_meta``, and two authorization
servers never share an entry.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.bluesky import oauth
from tests.factories.bluesky_oauth import patch_public_dns, valid_authserver_meta
from tests.support.time import NOW, fake_monotonic, freeze

AS = "https://bsky.social"
AS_WELL_KNOWN = f"{AS}/.well-known/oauth-authorization-server"
PDS = "https://pds.example.com"
PDS_WELL_KNOWN = f"{PDS}/.well-known/oauth-authorization-server"


def _meta_route(mock_http, url: str, issuer: str):
    """A route that mints a FRESH response per call, so call_count is the only thing
    that distinguishes a cache hit from a miss."""
    return mock_http.get(url).mock(
        side_effect=lambda request: httpx.Response(200, json=valid_authserver_meta(issuer))
    )


# ── the win itself ─────────────────────────────────────────────────────────────


def test_authserver_meta_is_fetched_once_within_the_ttl(monkeypatch, mock_http):
    patch_public_dns(monkeypatch)
    route = _meta_route(mock_http, AS_WELL_KNOWN, AS)

    first = oauth.fetch_authserver_meta(AS)
    second = oauth.fetch_authserver_meta(AS)

    assert route.call_count == 1  # the second call never touched the network
    assert first == second
    assert second["token_endpoint"] == f"{AS}/oauth/token"


def test_ttl_expiry_refetches(monkeypatch, mock_http):
    """``fake_monotonic`` rather than a bare ``freeze()``: freezegun pins
    ``time.monotonic`` to a constant, under which the entry would never expire."""
    patch_public_dns(monkeypatch)
    route = _meta_route(mock_http, AS_WELL_KNOWN, AS)

    with freeze(NOW), fake_monotonic() as clock:
        oauth.fetch_authserver_meta(AS)
        clock.advance(oauth._META_CACHE_TTL_SECONDS + 1)
        oauth.fetch_authserver_meta(AS)

    assert route.call_count == 2


# ── guard 1: successes only, never a negative cache ────────────────────────────


def test_a_failed_fetch_is_never_cached(monkeypatch, mock_http):
    """An AS outage must not be pinned for the whole TTL across every connection and
    the publish path — the very next call retries for real."""
    patch_public_dns(monkeypatch)
    responses = [
        httpx.Response(500, text="upstream down"),
        httpx.Response(200, json=valid_authserver_meta(AS)),
    ]
    route = mock_http.get(AS_WELL_KNOWN).mock(side_effect=lambda request: responses.pop(0))

    with pytest.raises(httpx.HTTPStatusError):
        oauth.fetch_authserver_meta(AS)
    assert oauth._META_CACHE == {}

    meta = oauth.fetch_authserver_meta(AS)

    assert route.call_count == 2  # recovery is immediate, not TTL-delayed
    assert meta["token_endpoint"] == f"{AS}/oauth/token"


def test_invalid_metadata_is_never_cached(monkeypatch, mock_http):
    """A 200 that fails ``is_valid_authserver_meta`` (issuer host mismatch here) must
    leave nothing behind — otherwise one poisoned response would be served for 600 s."""
    patch_public_dns(monkeypatch)
    mock_http.get(AS_WELL_KNOWN).mock(
        side_effect=lambda request: httpx.Response(
            200, json=valid_authserver_meta("https://evil.example")
        )
    )

    with pytest.raises(ValueError):
        oauth.fetch_authserver_meta(AS)

    assert oauth._META_CACHE == {}


# ── guard 2: callers can never reach the cached object ─────────────────────────


def test_caller_mutation_cannot_corrupt_the_cached_document(monkeypatch, mock_http):
    """Callers mutate the dicts they get (``send_par_auth_request`` does an in-place
    ``|=`` on a neighbouring dict), so every return is a deep copy."""
    patch_public_dns(monkeypatch)
    route = _meta_route(mock_http, AS_WELL_KNOWN, AS)

    meta = oauth.fetch_authserver_meta(AS)
    meta["token_endpoint"] = "https://evil.example/t"
    meta["scopes_supported"].append("evil")

    again = oauth.fetch_authserver_meta(AS)

    assert route.call_count == 1  # still a hit — the copy is what changed, not the entry
    assert again["token_endpoint"] == f"{AS}/oauth/token"
    assert "evil" not in again["scopes_supported"]


# ── guard 3: one entry per authorization server ────────────────────────────────


def test_distinct_authservers_get_distinct_entries(monkeypatch, mock_http):
    """A self-hosted PDS resolves to its own ``authserver_iss``; it must never be
    served the entryway's document (or vice versa)."""
    patch_public_dns(monkeypatch)
    entryway = _meta_route(mock_http, AS_WELL_KNOWN, AS)
    custom = _meta_route(mock_http, PDS_WELL_KNOWN, PDS)

    entryway_meta = oauth.fetch_authserver_meta(AS)
    custom_meta = oauth.fetch_authserver_meta(PDS)

    assert entryway.call_count == 1
    assert custom.call_count == 1
    assert entryway_meta["token_endpoint"] == f"{AS}/oauth/token"
    assert custom_meta["token_endpoint"] == f"{PDS}/oauth/token"


# ── the SSRF check is above the cache, not behind it ───────────────────────────


def test_unsafe_url_is_rejected_even_with_a_warm_cache(monkeypatch, mock_http):
    """A cache hit elides the network round-trip, never a validation: if the host
    starts resolving to a private address the very next call is refused."""
    patch_public_dns(monkeypatch)
    _meta_route(mock_http, AS_WELL_KNOWN, AS)

    oauth.fetch_authserver_meta(AS)  # warms the entry
    patch_public_dns(monkeypatch, blocked={"bsky.social"})

    with pytest.raises(ValueError, match="SSRF blocked"):
        oauth.fetch_authserver_meta(AS)
