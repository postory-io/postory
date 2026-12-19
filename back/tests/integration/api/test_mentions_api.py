"""Mention search: ``GET /api/accounts/{id}/mentions``.

Every outside call is stubbed: the Bluesky AppView through a mock transport
(the test asserts the request it would have sent), the X lookup by string.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.models.x_import import XImportedReply
from app.models.x_received_reply import XReceivedReply
from app.services.networks import mentions as net_mentions
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

LOOKUP = "app.services.x_connector_profile.fetch_x_user_by_username_status"
NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _url(connection_id, q: str, *, exact: bool = False) -> str:
    return f"/api/accounts/{connection_id}/mentions?q={q}" + ("&exact=1" if exact else "")


def _received(db, conn, pid: str, username: str, **kw) -> None:
    db.add(XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        parent_post_id="1", parent_kind="post", author_id=pid, author_username=username,
        text="hi", posted_at=NOW - timedelta(minutes=int(pid)), **kw,
    ))
    db.flush()


def _replied(db, conn, pid: str, username: str, **kw) -> None:
    db.add(XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        text="answer", posted_at=NOW, parent_post_id="p" + pid, parent_text="their post",
        parent_author_username=username, **kw,
    ))
    db.flush()


class _Lookup:
    """Stands in for the X handle lookup; records every handle asked."""

    def __init__(self, profiles: dict[str, dict]):
        self.profiles, self.asked = profiles, []

    async def __call__(self, handle: str, **_kw):
        self.asked.append(handle)
        return self.profiles.get(handle.lower()), True


@pytest.fixture()
def x_account(db):
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="7", platform_username="owner")
    return user, conn


def test_x_archive_candidates_most_seen_first_without_a_lookup(client, db, x_account, fake_redis, monkeypatch):
    user, conn = x_account
    lookup = _Lookup({})
    monkeypatch.setattr(LOOKUP, lookup)
    _received(db, conn, "10", "abby", author_display_name="Abby", author_verified=True,
              author_avatar_url="https://pbs.example/abby.jpg")
    _received(db, conn, "11", "Abby")  # the same person, another casing
    _replied(db, conn, "12", "abraham", parent_author_display_name="Abe Lincoln")
    _received(db, conn, "13", "zed", author_display_name="Ab Zed")  # name word match
    _received(db, conn, "14", "owner")  # the user's own handle never comes back
    _received(db, conn, "15", "nobody")
    other = make_x_connection(db, user, platform_user_id="8", platform_username="second")
    _received(db, other, "16", "abigail")  # another account's archive

    r = client.get(_url(conn.id, "@ab"), headers=auth_headers(user))

    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["platform"], body["state"], body["query"]) == ("x", "available", "ab")
    handles = [c["handle"].lower() for c in body["results"]]
    assert handles[0] == "abby" and set(handles) == {"abby", "abraham", "zed"}
    abby = body["results"][0]
    assert abby["display_name"] == "Abby" and abby["verified"] is True
    assert abby["avatar_url"] == "https://pbs.example/abby.jpg" and abby["source"] == "archive"
    abe = next(c for c in body["results"] if c["handle"] == "abraham")
    assert abe["verified"] is None  # an imported reply's parent carries no badge
    assert lookup.asked == []  # "ab" is under the lookup's minimum


def test_x_exact_handle_is_checked_once_then_cached(client, db, x_account, fake_redis, monkeypatch):
    user, conn = x_account
    lookup = _Lookup({"jack": {
        "username": "jack", "name": "jack", "avatar_url": "https://pbs.example/jack.jpg",
        "verified_type": "blue",
    }})
    monkeypatch.setattr(LOOKUP, lookup)
    _received(db, conn, "10", "jackie")

    first = client.get(_url(conn.id, "jack", exact=True), headers=auth_headers(user)).json()
    second = client.get(_url(conn.id, "JACK", exact=True), headers=auth_headers(user)).json()

    assert [c["handle"] for c in first["results"]] == ["jack", "jackie"]
    assert first["results"][0] == {
        "handle": "jack", "display_name": "jack", "avatar_url": "https://pbs.example/jack.jpg",
        "verified": True, "source": "lookup",
    }
    assert second["results"][0]["handle"] == "jack"
    assert lookup.asked == ["jack"]  # the second answer came from the cache


def test_x_exact_handle_in_the_archive_spends_no_lookup(client, db, x_account, fake_redis, monkeypatch):
    user, conn = x_account
    lookup = _Lookup({})
    monkeypatch.setattr(LOOKUP, lookup)
    _received(db, conn, "10", "jackie")

    body = client.get(_url(conn.id, "jackie", exact=True), headers=auth_headers(user)).json()

    assert [c["handle"] for c in body["results"]] == ["jackie"]
    assert lookup.asked == []


def test_x_lookup_waits_for_the_exact_flag(client, db, x_account, fake_redis, monkeypatch):
    """A typed prefix (no ``exact``) reads the archive only: the paid lookup
    runs once the composer saw the user pause on a whole handle."""
    user, conn = x_account
    lookup = _Lookup({"jack": {"username": "jack"}})
    monkeypatch.setattr(LOOKUP, lookup)

    for q in ("jac", "jack"):
        body = client.get(_url(conn.id, q), headers=auth_headers(user)).json()
        assert body["results"] == []
    assert lookup.asked == []

    body = client.get(_url(conn.id, "jack", exact=True), headers=auth_headers(user)).json()
    assert [c["handle"] for c in body["results"]] == ["jack"] and lookup.asked == ["jack"]


def test_x_lookup_stops_at_the_daily_cap(client, db, x_account, fake_redis, monkeypatch):
    user, conn = x_account
    lookup = _Lookup({})
    monkeypatch.setattr(LOOKUP, lookup)
    monkeypatch.setattr(net_mentions, "X_LOOKUP_DAILY_CAP", 2)

    for q in ("aaa", "bbb", "ccc"):
        assert client.get(_url(conn.id, q, exact=True), headers=auth_headers(user)).status_code == 200

    assert lookup.asked == ["aaa", "bbb"]


def test_x_lookup_stops_at_the_minute_cap(client, db, x_account, fake_redis, monkeypatch):
    user, conn = x_account
    lookup = _Lookup({})
    monkeypatch.setattr(LOOKUP, lookup)
    monkeypatch.setattr(net_mentions, "X_LOOKUP_MINUTE_CAP", 2)

    class _Frozen(datetime):  # one minute throughout: no boundary flake
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(net_mentions, "datetime", _Frozen)

    for q in ("aaaa", "bbbb", "cccc", "dddd"):
        assert client.get(_url(conn.id, q, exact=True), headers=auth_headers(user)).status_code == 200

    assert lookup.asked == ["aaaa", "bbbb"]
    # A refused minute spends nothing of the day.
    assert int(fake_redis.get(f"mentions:x:cap:{user.id}:{NOW:%Y%m%d}")) == 2


def test_x_not_a_handle_is_never_looked_up(client, db, x_account, fake_redis, monkeypatch):
    user, conn = x_account
    lookup = _Lookup({})
    monkeypatch.setattr(LOOKUP, lookup)

    body = client.get(_url(conn.id, "two words", exact=True), headers=auth_headers(user)).json()

    assert body["results"] == [] and lookup.asked == []


def test_bluesky_typeahead_call_shape_and_mapping(client, db, fake_redis, monkeypatch):
    user = make_user(db)
    conn = make_bluesky_connection(db, user, platform_user_id="did:plc:me", platform_username="me.bsky.social")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"actors": [
            {"did": "did:plc:a", "handle": "alice.bsky.social", "displayName": "Alice",
             "avatar": "https://cdn.bsky.app/a.jpg", "verification": {"verifiedStatus": "valid"}},
            {"did": "did:plc:b", "handle": "alfred.example.com", "displayName": ""},
            {"did": "did:plc:c", "handle": "handle.invalid"},
        ]})

    monkeypatch.setattr(
        net_mentions, "_bsky_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    r = client.get(_url(conn.id, "al") + "&limit=5", headers=auth_headers(user))

    assert r.status_code == 200, r.text
    (request,) = seen
    assert request.method == "GET"
    assert str(request.url).startswith(
        "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActorsTypeahead?"
    )
    assert dict(request.url.params) == {"q": "al", "limit": "5"}
    assert "authorization" not in request.headers
    assert r.json()["results"] == [
        {"handle": "alice.bsky.social", "display_name": "Alice",
         "avatar_url": "https://cdn.bsky.app/a.jpg", "verified": True, "source": "search"},
        {"handle": "alfred.example.com", "display_name": None, "avatar_url": None,
         "verified": None, "source": "search"},
    ]


def test_bluesky_appview_failure_is_no_results(client, db, fake_redis, monkeypatch):
    user = make_user(db)
    conn = make_bluesky_connection(db, user, platform_user_id="did:plc:me", platform_username="me.bsky.social")
    monkeypatch.setattr(
        net_mentions, "_bsky_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(502))),
    )

    body = client.get(_url(conn.id, "al"), headers=auth_headers(user)).json()

    assert (body["state"], body["results"]) == ("available", [])


def test_threads_is_not_available_and_calls_nothing(client, db, fake_redis, monkeypatch):
    user = make_user(db)
    conn = make_threads_connection(db, user, platform_user_id="t1", platform_username="me_threads")

    def boom(*_a, **_k):
        raise AssertionError("no outside call for Threads")

    monkeypatch.setattr(net_mentions, "_bsky_client", boom)
    monkeypatch.setattr(LOOKUP, boom)

    r = client.get(_url(conn.id, "abc"), headers=auth_headers(user))

    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["results"]) == ("not_available_yet", [])


def test_another_users_account_is_not_found(client, db, x_account, fake_redis):
    _owner, conn = x_account
    stranger = make_user(db)

    r = client.get(_url(conn.id, "abc"), headers=auth_headers(stranger))

    assert r.status_code == 404


def test_query_is_required(client, db, x_account, fake_redis):
    user, conn = x_account
    r = client.get(f"/api/accounts/{conn.id}/mentions?q=", headers=auth_headers(user))
    assert r.status_code == 422


def test_sign_in_is_required(client, db, x_account):
    _user, conn = x_account
    assert client.get(_url(conn.id, "abc")).status_code == 401
