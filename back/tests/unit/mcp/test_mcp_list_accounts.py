"""The archive listings over every account when none is named.

Claude's re-walk on ("find my past posts about tea and write one
new post in the same voice for Bluesky"): ``search_posts`` answered over every
account, then ``list_posts`` refused twice with
``account_choice_required`` before the model named each account in turn. Now
``list_posts`` and ``list_replies`` with no account named and no default list
every archive account, one page. What would be invisible if it broke:

* one keyset over every account, newest first — each row naming its account,
  ``accounts`` the ones read, an account with no archive named as not read;
* the cursor holds across accounts: page 2 continues page 1, no duplicate and
  no gap, for ``recent`` and a metric ``sort``; a cursor from another account
  set is refused, never walked;
* no auto-refresh on a merged read; the named account and the default win;
* each ``accounts`` entry keeps its freshness facts without the long import
  hint, which ``freshness_note`` says once;
* the cards: each row's own face; "not imported" only for an account that
  holds nothing, "No posts match" for a filter that found nothing;
* ``/api/v1/archive/posts`` the same, no 409.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.mcp import auto_refresh
from app.mcp.scopes import SCOPE_DATA
from app.mcp.tools_content import list_posts, list_replies
from app.mcp.tools_search import search_posts, search_replies, search_replies_by_parent
from app.models.x_import import XImportedPost, XImportedReply, XImportRun
from app.services import api_keys
from tests.factories import (
    make_linkedin_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _post(db, conn, days_ago: int, text: str, likes: int = 0):
    db.add(XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id,
        platform_post_id=f"p{uuid4().hex[:10]}", text=text, posted_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        permalink=f"https://example.invalid/{uuid4().hex[:8]}", likes=likes,
    ))


def _reply(db, conn, days_ago: int, text: str):
    db.add(XImportedReply(
        user_id=conn.user_id, social_connection_id=conn.id,
        platform_post_id=f"r{uuid4().hex[:10]}", text=text, posted_at=datetime.now(timezone.utc) - timedelta(days=days_ago),
        parent_post_id=f"parent{days_ago}", parent_text="the post answered",
    ))


@pytest.fixture()
def trio(db, monkeypatch):
    """X ``alpha`` (days 1, 3, 5), Threads ``thready`` (days 2, 4, 6),
    LinkedIn (no archive)."""
    user = make_user(db)
    alpha = make_x_connection(db, user, platform_user_id="1", platform_username="alpha", created_at=_AT)
    threads = make_threads_connection(db, user, platform_user_id="t1", platform_username="thready",
                                      created_at=_AT + timedelta(days=1))
    make_linkedin_connection(db, user, platform_username="linky", created_at=_AT + timedelta(days=2))
    for day, likes in ((1, 5), (3, 50), (5, 1)):
        _post(db, alpha, day, f"alpha tea {day}", likes)
        _reply(db, alpha, day, f"alpha reply {day}")
    for day, likes in ((2, 30), (4, 2), (6, 70)):
        _post(db, threads, day, f"thready day {day}", likes)
        _reply(db, threads, day, f"thready reply {day}")
    db.flush()
    as_caller(monkeypatch, db, user)
    return user, alpha, threads


@pytest.fixture()
def no_refresh(monkeypatch) -> list:
    """Records every refresh a read starts; a merged read starts none."""
    calls = []

    async def record(*args, **kwargs):
        calls.append(args)
        return None

    monkeypatch.setattr(auto_refresh, "refresh_before_read", record)
    return calls


def _texts(body) -> list[str]:
    return [i["text"] for i in body["items"]]


async def test_no_account_named_lists_every_archive_account_newest_first(db, fake_redis, trio, no_refresh):
    _user, alpha, threads = trio

    body = await list_posts()

    assert _texts(body) == ["alpha tea 1", "thready day 2", "alpha tea 3", "thready day 4",
                            "alpha tea 5", "thready day 6"]
    assert {(i["connection_id"], i["platform"], i["handle"]) for i in body["items"]} == {
        (str(alpha.id), "x", "alpha"), (str(threads.id), "threads", "thready"),
    }
    assert [a["connection_id"] for a in body["accounts"]] == [str(alpha.id), str(threads.id)]
    assert "linky · LinkedIn" in body["accounts_note"] and "newest first" in body["accounts_note"]
    assert no_refresh == []  # one call cannot wait on a walk per account


@pytest.mark.parametrize("sort", ["recent", "likes"])
async def test_the_cursor_holds_across_accounts(db, fake_redis, trio, no_refresh, sort):
    whole = _texts(await list_posts(sort=sort, limit=100))
    seen, cursor = [], None
    for _page in range(4):
        page = await list_posts(sort=sort, limit=2, cursor=cursor)
        seen += _texts(page)
        cursor = page.get("next_cursor")
        if not page["has_more"]:
            break
    assert seen == whole and len(whole) == 6  # no duplicate, no gap
    if sort == "likes":
        assert whole[:2] == ["thready day 6", "alpha tea 3"]


async def test_q_and_a_date_range_span_every_account(db, fake_redis, trio, no_refresh):
    assert _texts(await list_posts(q="tea")) == ["alpha tea 1", "alpha tea 3", "alpha tea 5"]
    assert _texts(await list_posts(days=3)) == ["alpha tea 1", "thready day 2"]


async def test_a_cursor_from_another_account_set_is_refused(db, fake_redis, trio, no_refresh):
    user, _alpha, _threads = trio
    page = await list_posts(limit=2)
    make_threads_connection(db, user, platform_user_id="t2", platform_username="second")
    db.flush()

    with pytest.raises(ToolError) as refused:
        await list_posts(limit=2, cursor=page["next_cursor"])
    assert '"code":"bad_cursor"' in str(refused.value)


async def test_list_replies_merges_every_account(db, fake_redis, trio, no_refresh):
    _user, alpha, threads = trio

    first = await list_replies(limit=4)
    rest = await list_replies(limit=4, cursor=first["next_cursor"])

    assert _texts(first) + _texts(rest) == [
        "alpha reply 1", "thready reply 2", "alpha reply 3", "thready reply 4",
        "alpha reply 5", "thready reply 6",
    ]
    assert first["items"][1]["connection_id"] == str(threads.id)
    assert [a["connection_id"] for a in first["accounts"]] == [str(alpha.id), str(threads.id)]


async def test_the_named_account_and_the_default_still_win(db, fake_redis, trio, no_refresh):
    user, alpha, threads = trio

    named = await list_posts(connection_id=str(threads.id))
    assert _texts(named) == ["thready day 2", "thready day 4", "thready day 6"]
    assert "accounts" not in named and "connection_id" not in named["items"][0]

    user.mcp_default_connection_id = alpha.id
    db.flush()
    default = await list_replies()
    assert _texts(default) == ["alpha reply 1", "alpha reply 3", "alpha reply 5"]
    assert "accounts" not in default


async def test_the_stale_hint_is_said_once_not_per_account(db, fake_redis, trio, no_refresh):
    body = await list_posts()

    for account in body["accounts"]:
        assert "hint" not in (account.get("freshness") or {})
    # Neither account was ever refreshed: each keeps the fact, the note says it once.
    assert all(a["freshness"]["stale"] for a in body["accounts"])
    assert body["freshness_note"].count("Over an hour old") == 1
    assert "@alpha · X" in body["freshness_note"] and "@thready · Threads" in body["freshness_note"]


def _counts_reread(db, conn, hours_ago: int) -> XImportRun:
    """A landed refresh whose posts walk re-read the latest posts' counts."""
    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    run = XImportRun(
        user_id=conn.user_id, social_connection_id=conn.id, requested_posts=0, requested_replies=0,
        kind="refresh", trigger="user", status="completed", created_at=at, started_at=at, completed_at=at,
        credit_budget=1, credits_charged=1, result_json={"streams": ["posts"], "posts": {"pages": 1}},
    )
    db.add(run)
    db.flush()
    return run


@pytest.mark.parametrize("read", [lambda **kw: list_posts(**kw), lambda **kw: search_posts(query="tea day", **kw)],
                         ids=["list", "search"])
async def test_a_merged_read_keeps_each_accounts_metrics_refreshed_at(db, fake_redis, trio, no_refresh, read):
    """An accounts entry keeps every freshness fact a one-account read
    of it carries — when its counts were re-read too — only the hint moves."""
    _user, alpha, threads = trio
    run = _counts_reread(db, alpha, hours_ago=3)

    body = await read()

    by_id = {a["connection_id"]: a["freshness"] for a in body["accounts"]}
    for conn in (alpha, threads):
        alone = (await read(connection_id=str(conn.id)))["freshness"]
        merged = by_id[str(conn.id)]
        assert merged == {k: v for k, v in alone.items() if k != "hint"}
    assert by_id[str(alpha.id)]["metrics_refreshed_at"] == run.completed_at.isoformat()
    assert by_id[str(threads.id)]["metrics_refreshed_at"] is None  # never re-read


@pytest.mark.parametrize("read", [
    lambda: list_replies(), lambda: search_replies(query="reply"),
    lambda: search_replies_by_parent(query="answered"),
], ids=["list", "search", "by_parent"])
async def test_a_merged_replies_read_dates_each_accounts_newest_saved(db, fake_redis, trio, no_refresh, read):
    """Own replies are never refreshed, so no note offers a paid refresh of them."""
    _user, alpha, threads = trio
    body = await read()

    for account in body["accounts"]:
        assert "newest_saved_reply_at" in account["freshness"] and "hint" not in account["freshness"]
    by_id = {a["connection_id"]: a["freshness"]["newest_saved_reply_at"] for a in body["accounts"]}
    note = body["freshness_note"]
    assert f"@alpha · X {by_id[str(alpha.id)][:10]} UTC" in note
    said = by_id[str(threads.id)]
    assert f"@thready · Threads {said[:10] + ' UTC' if said else 'none saved'}" in note
    assert "does not mean there were none" in note and "1 credit" not in note


async def test_the_posts_card_draws_each_rows_own_face(db, fake_redis, trio, no_refresh, monkeypatch):
    from app.mcp.widgets import payload_faces
    from app.mcp.widgets.payloads import posts_payload

    _user, alpha, threads = trio
    looked = []

    def face(platform, handle, connection_id):
        looked.append((platform, handle, connection_id))
        return {"name": handle.title(), "avatar_url": f"https://pbs.twimg.com/profile_images/{handle}.jpg"}

    monkeypatch.setattr(payload_faces, "connection_face", face)
    payload = posts_payload("list_posts", await list_posts(limit=2), {})

    assert [(i["handle"], i["platform"], i["avatar_url"]) for i in payload["items"]] == [
        ("alpha", "x", "https://pbs.twimg.com/profile_images/alpha.jpg"),
        ("thready", "threads", "https://pbs.twimg.com/profile_images/thready.jpg"),
    ]
    assert ("x", "alpha", str(alpha.id)) in looked and ("threads", "thready", str(threads.id)) in looked


def test_a_reply_in_a_merged_conversation_shows_its_accounts_network():
    from app.mcp.widgets.payloads_replies import my_replies_payload

    cid = "00000000-0000-4000-8000-0000000000c2"
    body = {"items": [{"parent": {"id": "p1", "text": "the post"}, "similarity": 0.7,
                       "connection_id": cid, "platform": "threads", "handle": "thready",
                       "replies": [{"id": "r1", "text": "mine", "permalink": None}]}]}

    group = my_replies_payload("search_replies_by_parent", body, {})["groups"][0]

    assert (group["replies"][0]["handle"], group["replies"][0]["platform"]) == ("thready", "threads")


def _block(saved: int, **extra) -> dict:
    return {"stale": False, "initial_import_needed": True, "missing_streams": ["posts"],
            "saved": {"posts": saved}, **extra}


@pytest.mark.parametrize(("body", "needed", "importing"), [
    ({"freshness": _block(0)}, True, False),                            # holds nothing: not imported
    ({"freshness": _block(212)}, False, False),                         # partly imported, q found none
    ({"freshness": _block(0, refreshing={"run_id": "r"})}, False, True),  # first import walking
    ({"freshness": {"stale": False}}, False, False),                    # fully imported
    ({"accounts": [{"freshness": _block(0)}, {"freshness": _block(0)}]}, True, False),
    ({"accounts": [{"freshness": _block(0)}, {"label": "@b · X"}]}, False, False),
])
def test_not_imported_only_when_the_account_holds_nothing(body, needed, importing):
    from app.mcp.widgets.payloads import posts_payload

    payload = posts_payload("list_posts", {"items": [], **body}, {"q": "tea"})

    assert (payload["import_needed"], payload["importing"]) == (needed, importing)


async def test_the_rest_listing_answers_every_account_with_no_409(fastapi_app, db, fake_redis, trio, no_refresh):
    user, alpha, threads = trio
    _row, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_DATA])
    db.commit()
    headers = {"Authorization": f"Bearer {key}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        first = await client.get("/api/v1/archive/posts", params={"limit": 4}, headers=headers)
        assert first.status_code == 200, first.text
        rest = await client.get("/api/v1/archive/posts", headers=headers,
                                params={"limit": 4, "cursor": first.json()["next_cursor"]})

    assert rest.status_code == 200, rest.text
    assert len(first.json()["items"]) + len(rest.json()["items"]) == 6
    assert [a["connection_id"] for a in first.json()["accounts"]] == [str(alpha.id), str(threads.id)]


async def test_the_rest_merged_listing_keeps_metrics_refreshed_at(fastapi_app, db, fake_redis, trio, no_refresh):
    """On /api/v1: the merged read's accounts carry the one-account read's stamp."""
    user, alpha, threads = trio
    run = _counts_reread(db, alpha, hours_ago=3)
    _row, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_DATA])
    db.commit()
    headers = {"Authorization": f"Bearer {key}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        merged = await client.get("/api/v1/archive/posts", params={"refresh": "false"}, headers=headers)
        alone = await client.get("/api/v1/archive/posts", headers=headers,
                                 params={"refresh": "false", "connection_id": str(alpha.id)})

    assert merged.status_code == alone.status_code == 200, merged.text
    by_id = {a["connection_id"]: a["freshness"] for a in merged.json()["accounts"]}
    stamp = alone.json()["freshness"]["metrics_refreshed_at"]
    assert by_id[str(alpha.id)]["metrics_refreshed_at"] == stamp == run.completed_at.isoformat()
    assert by_id[str(threads.id)]["metrics_refreshed_at"] is None
    assert all("hint" not in block for block in by_id.values())
