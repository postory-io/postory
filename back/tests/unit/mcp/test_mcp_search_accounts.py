"""The archive searches over every account when none is named.

A user's claude.ai walk (2026-11-20 09:06Z): "write three posts and
schedule them on X, Bluesky and LinkedIn" — the model called ``search_posts``
for context with no ``connection_id``, got ``account_choice_required`` and
Claude showed "1 failed" mid-ask. Now ``search_posts``, ``search_replies``
and ``search_replies_by_parent`` with no account named and no default search
every account that keeps an archive. What would be invisible if it broke:

* the hits of every archive account ranked together by words matched, each
  naming its account, ``accounts`` naming the searched ones, an account on a
  network with no archive (LinkedIn) skipped and named in ``accounts_note``;
* ``limit`` is the whole answer's, and ``limit_reached`` stays truthful;
* the named account and the default still win (one account, as before);
* one account's search failing leaves the others' hits and is a note;
* the same over ``/api/v1``, with no 409.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.mcp import tools_search
from app.models.x_import import XImportedPost, XImportedReply
from app.mcp.scopes import SCOPE_DATA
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

#: alpha's rows share two of these words, thready's one, so alpha ranks first.
Q = "alpha post reply parent"
_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
_POSTED = datetime(2026, 8, 10, tzinfo=timezone.utc)


def _seed(db, user, conn, handle: str) -> None:
    db.add(XImportedPost(
        user_id=user.id, social_connection_id=conn.id, platform_post_id=uuid.uuid4().hex[:12],
        text=f"{handle} post", posted_at=_POSTED,
    ))
    db.add(XImportedReply(
        user_id=user.id, social_connection_id=conn.id, platform_post_id=uuid.uuid4().hex[:12],
        text=f"{handle} reply", posted_at=_POSTED, parent_post_id=f"{handle}-parent",
        parent_text=f"{handle} parent",
    ))
    db.flush()


@pytest.fixture()
def trio(db, monkeypatch):
    """X ``alpha`` (best match), Threads ``thready`` (next) and LinkedIn (no archive)."""
    user = make_user(db)
    alpha = make_x_connection(db, user, platform_user_id="1", platform_username="alpha", created_at=_AT)
    threads = make_threads_connection(db, user, platform_user_id="t1", platform_username="thready",
                                      created_at=_AT + timedelta(days=1))
    linkedin = make_linkedin_connection(db, user, platform_username="linky", created_at=_AT + timedelta(days=2))
    _seed(db, user, alpha, "alpha")
    _seed(db, user, threads, "thready")
    as_caller(monkeypatch, db, user)
    return user, alpha, threads, linkedin


@pytest.fixture()
def embeds() -> list:
    """Kept for the signatures: the searches match words now."""
    return []


def _first_word(text: str) -> str:
    return text.split()[0]


@pytest.mark.parametrize("tool", ["search_posts", "search_replies"])
async def test_no_account_named_searches_every_archive_account_ranked_together(
    db, fake_redis, trio, embeds, tool,
):
    _user, alpha, threads, _linkedin = trio

    body = await getattr(tools_search, tool)(query=Q)

    assert [_first_word(i["text"]) for i in body["items"]] == ["alpha", "thready"]
    assert [(i["connection_id"], i["platform"], i["handle"]) for i in body["items"]] == [
        (str(alpha.id), "x", "alpha"), (str(threads.id), "threads", "thready"),
    ]
    assert [a["connection_id"] for a in body["accounts"]] == [str(alpha.id), str(threads.id)]
    assert "linky · LinkedIn" in body["accounts_note"] and "no archive" in body["accounts_note"]
    assert all("hint" not in (a.get("freshness") or {}) for a in body["accounts"])  # said once
    assert "limit_reached" not in body


async def test_replies_by_parent_merges_the_groups_each_naming_its_account(db, fake_redis, trio, embeds):
    _user, alpha, threads, _linkedin = trio

    body = await tools_search.search_replies_by_parent(query=Q)

    assert [g["parent"]["id"] for g in body["items"]] == ["alpha-parent", "thready-parent"]
    assert [g["connection_id"] for g in body["items"]] == [str(alpha.id), str(threads.id)]
    assert body["items"][1]["replies"][0]["text"] == "thready reply"


async def test_the_limit_is_the_whole_answers(db, fake_redis, trio, embeds):
    body = await tools_search.search_posts(query=Q, limit=1)

    assert [_first_word(i["text"]) for i in body["items"]] == ["alpha"]
    assert body["limit_reached"] is True


async def test_the_named_account_and_the_default_still_win(db, fake_redis, trio, embeds):
    user, alpha, threads, _linkedin = trio

    named = await tools_search.search_posts(query=Q, connection_id=str(threads.id))
    assert [_first_word(i["text"]) for i in named["items"]] == ["thready"]
    assert "accounts" not in named and "connection_id" not in named["items"][0]

    user.mcp_default_connection_id = alpha.id
    db.flush()
    default = await tools_search.search_replies(query=Q)
    assert [_first_word(i["text"]) for i in default["items"]] == ["alpha"]
    assert "accounts" not in default


async def test_one_account_failing_leaves_the_others_and_is_a_note(db, fake_redis, trio, embeds, monkeypatch):
    _user, alpha, threads, _linkedin = trio
    real = tools_search._run_search

    def run(service_fn, scope, *args):
        if scope[0].id == alpha.id:
            raise RuntimeError("one archive is down")
        return real(service_fn, scope, *args)

    monkeypatch.setattr(tools_search, "_run_search", run)
    body = await tools_search.search_posts(query=Q)

    assert [_first_word(i["text"]) for i in body["items"]] == ["thready"]
    assert [a["connection_id"] for a in body["accounts"]] == [str(threads.id)]
    assert "Read failed for @alpha · X" in body["accounts_note"]


async def test_one_archive_account_beside_linkedin_is_still_that_one(db, fake_redis, embeds, monkeypatch):
    """A sole archive account needs no merge: it answers as before."""
    user = make_user(db)
    alpha = make_x_connection(db, user, platform_user_id="1", platform_username="alpha", created_at=_AT)
    make_linkedin_connection(db, user, platform_username="linky", created_at=_AT + timedelta(days=1))
    _seed(db, user, alpha, "alpha")
    as_caller(monkeypatch, db, user)

    body = await tools_search.search_posts(query=Q)

    assert [_first_word(i["text"]) for i in body["items"]] == ["alpha"]
    assert "accounts" not in body and "accounts_note" not in body


async def test_the_rest_search_answers_every_account_with_no_409(fastapi_app, db, fake_redis, trio, embeds):
    user, alpha, threads, _linkedin = trio
    _row, key = api_keys.create_key(db, user, name="script", scopes=[SCOPE_DATA])
    db.commit()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(fastapi_app), base_url="http://test") as client:
        response = await client.get("/api/v1/archive/search/posts", params={"query": Q},
                                    headers={"Authorization": f"Bearer {key}"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [i["connection_id"] for i in body["items"]] == [str(alpha.id), str(threads.id)]
    assert [a["connection_id"] for a in body["accounts"]] == [str(alpha.id), str(threads.id)]
    assert json.dumps(body).count("account_choice_required") == 0


async def test_the_cards_name_each_hits_account(db, fake_redis, trio, embeds, monkeypatch):
    """The posts and "Your replies" cards draw each row's own account, its
    photo too (the merged card drew initials)."""
    from app.mcp.widgets import payload_faces
    from app.mcp.widgets.payloads import posts_payload
    from app.mcp.widgets.payloads_replies import my_replies_payload

    monkeypatch.setattr(payload_faces, "connection_face", lambda platform, handle, cid: {
        "avatar_url": f"https://pbs.twimg.com/profile_images/{handle}.jpg"})

    posts = posts_payload("search_posts", await tools_search.search_posts(query=Q), {"query": Q})
    # These seeds have no link: the row's network is the hit's own.
    assert [(i["handle"], i["platform"]) for i in posts["items"]] == [("alpha", "x"), ("thready", "threads")]

    replies = my_replies_payload("search_replies", await tools_search.search_replies(query=Q), {})
    assert [(i["handle"], i["platform"]) for i in replies["items"]] == [("alpha", "x"), ("thready", "threads")]

    groups = my_replies_payload(
        "search_replies_by_parent", await tools_search.search_replies_by_parent(query=Q), {},
    )
    assert [g["replies"][0]["handle"] for g in groups["groups"]] == ["alpha", "thready"]
    rows = posts["items"] + replies["items"] + [g["replies"][0] for g in groups["groups"]]
    assert [r["avatar_url"].rsplit("/", 1)[1] for r in rows] == ["alpha.jpg", "thready.jpg"] * 3
