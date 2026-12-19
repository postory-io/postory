"""Review: the chat's reads of the user's data say what they covered.

* ``received_live.read_post`` on a conversation it could not read whole
  (Threads' page budget spent, the network cut off after a page) is
  ``partial``: what it read is stored, ``calls`` and ``stop`` say how far it
  got, never ``checked``;
* ``received_live.owning_connections`` says from the store alone, free,
  which of the user's channels hold a named post as theirs;
* ``get_my_posts`` (the chat tool) states when the saved posts were last
  refreshed, and never refreshes.

Only the provider is faked (``httpx.MockTransport``).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.agents.tools import historical_posts_tools as htools
from app.models.x_import import XImportRun
from app.services.x_data import received_live, received_platform, runs
from tests.factories import make_bluesky_connection, make_threads_connection, make_user, make_x_connection
from tests.factories.x_archive import make_x_imported_post
from tests.test_x_data_received_platforms import _no_voice, _owner, _rows, _serve, _threads_row  # noqa: F401

pytestmark = pytest.mark.db


def _threads(db):
    user = make_user(db)
    conn = make_threads_connection(db, user, platform_username="me")
    make_x_imported_post(db, user, conn, platform_post_id="1000", text="my post",
                         permalink="https://www.threads.com/@me/post/C1000")
    return user, conn


def _endless_pages(calls: list, *, fail_after: int | None = None):
    """A conversation that always has a next page; one new comment a page."""
    def handler(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/conversation"):
            return httpx.Response(404)
        calls.append(request.url.params.get("after"))
        n = len(calls)
        if fail_after is not None and n > fail_after:
            raise httpx.ConnectError("cut off")
        return httpx.Response(200, json={
            "data": [_threads_row(str(2000 + n), "1000", minute=n)],
            "paging": {"cursors": {"after": f"c{n}"}, "next": f"https://graph.threads.net/next/{n}"},
        })
    return handler


def test_a_threads_post_past_the_page_budget_is_partial_never_checked(db, monkeypatch):
    user, conn = _threads(db)
    calls: list = []
    _serve(monkeypatch, _endless_pages(calls))

    out = received_live.read_post(str(user.id), str(conn.id), "1000")

    assert out["status"] == "partial" and out["stop"] == "page_budget"
    assert out["calls"] == received_platform.MAX_PAGES == len(calls)
    assert out["new"] == out["found"] == received_platform.MAX_PAGES, "what was read is stored"
    assert len(_rows(db, conn)) == received_platform.MAX_PAGES


def test_a_threads_read_cut_off_after_its_first_page_is_partial(db, monkeypatch):
    user, conn = _threads(db)
    calls: list = []
    _serve(monkeypatch, _endless_pages(calls, fail_after=1))

    out = received_live.read_post(str(user.id), str(conn.id), "1000")

    assert out["status"] == "partial" and out["stop"] == "transport"
    assert out["calls"] == 1 and out["new"] == 1


def test_a_whole_conversation_is_checked_and_states_its_calls(db, monkeypatch):
    user, conn = _threads(db)

    def one_page(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [_threads_row("2001", "1000")], "paging": {}})

    _serve(monkeypatch, one_page)

    out = received_live.read_post(str(user.id), str(conn.id), "1000")

    assert out == {"status": "checked", "post_id": "1000", "new": 1, "found": 1, "calls": 1}


def test_only_the_channel_that_holds_the_post_owns_it(db):
    user = make_user(db)
    bsky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    x = make_x_connection(db, user)
    make_x_imported_post(db, user, x, platform_post_id="1900000000000000001", text="an x post")
    threads = make_threads_connection(db, user, platform_username="me")
    stranger = make_user(db)
    theirs = make_x_connection(db, stranger)
    make_x_imported_post(db, stranger, theirs, platform_post_id="1900000000000000002", text="not mine")
    ids = [str(bsky.id), str(x.id), str(threads.id), str(theirs.id)]
    own_uri = f"at://{bsky.platform_user_id}/app.bsky.feed.post/new1"

    assert received_live.owning_connections(str(user.id), ids, own_uri) == [str(bsky.id)]
    assert received_live.owning_connections(
        str(user.id), ids, "https://bsky.app/profile/me.bsky.social/post/new1") == [str(bsky.id)]
    assert received_live.owning_connections(
        str(user.id), ids, "https://x.com/me/status/1900000000000000001") == [str(x.id)]
    assert received_live.owning_connections(str(user.id), ids, "1900000000000000002") == [], (
        "another user's channel is never searched")
    assert received_live.owning_connections(str(user.id), ids, "at://did:plc:other/app.bsky.feed.post/p") == []
    assert received_live.owning_connections(str(user.id), ids, "not a post") == []


def _ctx(user, conn):
    return SimpleNamespace(state={"_user_id": str(user.id), "social_connection_id": str(conn.id),
                                  "social_connection_platform": conn.platform})


def _refreshed(db, user, conn, *, ago: timedelta) -> datetime:
    run = runs.create_run(db, connection=conn, actor=user, kind="refresh", enqueue=False)
    at = datetime.now(timezone.utc).replace(second=0, microsecond=0) - ago
    db.query(XImportRun).filter(XImportRun.id == run.id).update(
        {"status": "completed", "started_at": at, "created_at": at})
    db.commit()
    return at


def test_my_posts_state_when_they_were_last_refreshed_and_charge_nothing(db, monkeypatch):
    user = _owner(db)
    conn = make_bluesky_connection(db, user)
    make_x_imported_post(db, user, conn, text="today's post", posted_at=datetime.now(timezone.utc))
    at = _refreshed(db, user, conn, ago=timedelta(hours=3))

    async def never(*_a, **_k):
        raise AssertionError("get_my_posts never refreshes")

    monkeypatch.setattr(htools, "_search_posts", never)

    out = asyncio.run(htools.get_my_posts("recent", _ctx(user, conn)))

    stamp = at.strftime("%Y-%m-%d %H:%M")  # the user's zone is UTC by default
    assert out["count"] == 1 and out["freshness"]["refreshed_at_local"] == stamp
    say = out["freshness"]["tell_user"]
    # Named in words, never as v1's refresh_channel tool: the chat agent refreshes by its data action.
    assert stamp in say and "a refresh of the channel's data" in say, "three hours old: the refresh is named"
    # r2 R2-04: the stamp is the last successful refresh, and a post published
    # through Postory since is saved at once — only an outside one may be missing.
    assert "last successful refresh" in say and "outside Postory" in say
    assert "may be missing" in say and "is not in them" not in say


@pytest.mark.usefixtures("no_paused_channels")  # a second, unpaid channel
def test_fresh_posts_name_no_refresh_and_a_never_refreshed_channel_says_so(db):
    user = _owner(db)
    fresh = make_bluesky_connection(db, user)
    make_x_imported_post(db, user, fresh, text="a post")
    _refreshed(db, user, fresh, ago=timedelta(minutes=10))
    never = make_threads_connection(db, user)
    make_x_imported_post(db, user, never, text="a post")

    say = asyncio.run(htools.get_my_posts("recent", _ctx(user, fresh)))["freshness"]["tell_user"]
    assert "a refresh of the channel's data" not in say

    out = asyncio.run(htools.get_my_posts("recent", _ctx(user, never)))["freshness"]
    assert out["refreshed_at_local"] is None and "never refreshed" in out["tell_user"]
