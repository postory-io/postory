"""The smaller gaps: a draft's first comment and per-part waits, stored
as the composer stores them; media library folders on list and save;
``get_connect_link``; ``list_scheduled``'s ``include`` and card fields; and the
same over ``/api/v1``. R2 is a dict (``store``)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
from fastmcp.exceptions import ToolError

from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.services import api_keys, post_labels
from app.services.media_library_folders import create_folder
from tests.factories import make_bluesky_connection, make_post, make_post_media, make_scheduled_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error, make_asset, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db

_BASE = datetime.now(timezone.utc) + timedelta(days=3)


@pytest.fixture()
def one(db, monkeypatch):
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, connection


def _post(db, post_id) -> Post:
    db.expire_all()
    return db.get(Post, UUID(str(post_id)))


# --------------------------------------------------------------------------- #
# first comment and per-part waits
# --------------------------------------------------------------------------- #
async def test_first_comment_and_waits_are_stored_as_the_composer_stores_them(db, fake_redis, one):
    from app.mcp.tools_drafts import create_draft, get_draft, update_draft

    created = await create_draft(
        parts=[{"text": "one"}, {"text": "two", "delay_seconds": 120}, {"text": "three"}],
        first_comment="Link: https://example.com", first_comment_delay_seconds=300,
    )
    draft = created["draft"]
    assert draft["first_comment"] == "Link: https://example.com"
    assert draft["first_comment_delay_seconds"] == 300
    assert [p.get("delay_seconds") for p in draft["parts"]] == [None, 120, None]

    post = _post(db, draft["id"])
    assert post.first_comment == "Link: https://example.com" and post.first_comment_delay_seconds == 300
    segments = sorted(post.segments, key=lambda s: s.position)
    assert [s.delay_seconds for s in segments] == [120, None]

    # An edit that leaves them out keeps them; "" removes the comment.
    full = (await get_draft(post_id=draft["id"]))["draft"]
    assert full["first_comment"] == "Link: https://example.com" and full["parts"][1]["delay_seconds"] == 120
    kept = (await update_draft(post_id=draft["id"], event_date="2026-09-21"))["draft"]
    assert kept["first_comment"] == "Link: https://example.com"
    cleared = (await update_draft(post_id=draft["id"], first_comment=""))["draft"]
    assert "first_comment" not in cleared and _post(db, draft["id"]).first_comment is None


async def test_a_bad_wait_or_an_over_long_comment_writes_nothing(db, monkeypatch, fake_redis):
    from app.mcp.tools_drafts import create_draft

    user = make_user(db)
    make_bluesky_connection(db, user)
    as_caller(monkeypatch, db, user)
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}, {"text": "two", "delay_seconds": 30}])
    assert error(raised)["code"] == "validation_failed"
    # Bluesky counts graphemes (`post_length`): 300 is its limit.
    with pytest.raises(ToolError) as raised:
        await create_draft(parts=[{"text": "one"}], first_comment="é" * 301)
    body = error(raised)
    assert body["code"] == "first_comment_too_long" and (body["limit"], body["count"]) == (300, 301)
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


# --------------------------------------------------------------------------- #
# media library folders
# --------------------------------------------------------------------------- #
async def test_list_filters_by_folder_and_save_files_into_one(db, fake_redis, one, store):
    from app.mcp.tools_media_library import list_media_library, save_media_to_library

    user, connection = one
    folder = create_folder(db, user.id, None, "Launch")
    inside = make_asset(db, user, store, name="in.png", folder_id=folder.id)
    loose = make_asset(db, user, store, name="loose.png", age_s=10)

    first = await list_media_library()
    assert first["folders"] == [{"id": str(folder.id), "name": "Launch"}]
    by_id = {i["id"]: i for i in first["items"]}
    assert by_id[str(inside.id)]["folder"] == {"id": str(folder.id), "name": "Launch"}
    assert "folder" not in by_id[str(loose.id)]
    assert [i["id"] for i in (await list_media_library(folder="launch"))["items"]] == [str(inside.id)]
    assert [i["id"] for i in (await list_media_library(folder="root"))["items"]] == [str(loose.id)]
    with pytest.raises(ToolError) as raised:
        await list_media_library(folder="Nope")
    assert error(raised)["code"] == "media_folder_not_found"

    post = make_post(db, user, social_connection_id=connection.id)
    video = make_post_media(db, post, media_type="video", file_size=3_000_000)
    store["objects"][video.r2_key] = video.file_size
    saved = await save_media_to_library(media_id=str(video.id), folder=str(folder.id))
    assert saved["asset"]["folder"] == {"id": str(folder.id), "name": "Launch"}
    db.expire_all()
    assert db.get(MediaAsset, UUID(saved["asset"]["id"])).folder_id == folder.id


# --------------------------------------------------------------------------- #
# get_connect_link
# --------------------------------------------------------------------------- #
async def test_connect_link_opens_the_channels_page_for_a_registry_network(db, fake_redis, one):
    from app.mcp.tools_accounts import get_connect_link
    from app.services.networks.registry import publish_platforms

    for network in publish_platforms():
        body = await get_connect_link(network=network)
        assert body["connect_url"].endswith(f"/settings/channels?connect={network}")
        assert body["network"] == network and body["label"] and body["next"] == "list_accounts"


# --------------------------------------------------------------------------- #
# list_scheduled: card fields and include
# --------------------------------------------------------------------------- #
async def test_list_scheduled_rows_carry_card_facts_and_include_adds_drafts(db, fake_redis, one):
    from app.mcp.tools_publish import list_scheduled

    user, connection = one
    queued = make_post(db, user, content="queued", status="scheduled", social_connection_id=connection.id)
    make_post_media(db, queued)
    make_scheduled_post(db, user, post=queued, connection=connection, scheduled_at=_BASE)
    draft = make_post(db, user, content="a draft", social_connection_id=connection.id)
    label = post_labels.create_label(db, user.id, "launch")
    post_labels.attach(db, user.id, queued.id, label.id)
    post_labels.attach(db, user.id, draft.id, label.id)
    db.commit()

    page = await list_scheduled(tag="Launch", include=["drafts", "published"])
    (item,) = page["items"]
    assert item["post_id"] == str(queued.id) and item["labels"] == ["launch"]
    assert item["connection_id"] == str(connection.id) and item["platform"] == "x" and item["handle"] == "me"
    assert item["media_count"] == 1 and item["media_url"] and item["url"].endswith(str(queued.id))
    assert [d["id"] for d in page["drafts"]] == [str(draft.id)]
    assert page["drafts"][0]["url"].endswith(str(draft.id))
    assert page["published"] == []
    assert "drafts" not in await list_scheduled()


async def test_a_range_with_no_draft_in_it_says_others_wait(db, fake_redis, one):
    """An app asking for the days ahead was told "no drafts" while two undated ones waited
    on the day they were made."""
    from app.mcp.tools_publish import list_scheduled

    user, connection = one
    today = datetime.now(timezone.utc).date()
    ahead = {"since": (today + timedelta(days=2)).isoformat(), "until": (today + timedelta(days=20)).isoformat()}
    assert "drafts_outside_range" not in await list_scheduled(include=["drafts"], **ahead)

    make_post(db, user, content="a draft", social_connection_id=connection.id)
    db.commit()
    page = await list_scheduled(include=["drafts"], **ahead)
    assert page["drafts"] == [] and page["drafts_outside_range"] is True
    # Said only where it is true and asked: a range that holds the draft, no range, no include, another label.
    around = {"since": (today - timedelta(days=2)).isoformat(), "until": (today + timedelta(days=2)).isoformat()}
    for args in ({"include": ["drafts"], **around}, {"include": ["drafts"]}, ahead,
                 {"include": ["drafts"], "tag": "none", **ahead}):
        assert "drafts_outside_range" not in await list_scheduled(**args), args

    # Several accounts in one list: true when any of them has one.
    make_x_connection(db, user, platform_user_id="2", platform_username="second")
    db.commit()
    merged = await list_scheduled(include=["drafts"], **ahead)
    assert len(merged["accounts"]) == 2 and merged["drafts"] == [] and merged["drafts_outside_range"] is True

    # A draft inside the range is no reason to keep the other one quiet, before the range or after it.
    inside = make_post(db, user, content="dated ahead", social_connection_id=connection.id,
                       event_date=datetime.now(timezone.utc) + timedelta(days=5))
    db.commit()
    for page in (await list_scheduled(include=["drafts"], **ahead),
                 await list_scheduled(include=["drafts"], connection_id=str(connection.id), **ahead)):
        assert [d["id"] for d in page["drafts"]] == [str(inside.id)] and page["drafts_outside_range"] is True
    before = await list_scheduled(include=["drafts"], connection_id=str(connection.id), **around)
    assert len(before["drafts"]) == 1 and before["drafts_outside_range"] is True
    both = {"since": around["since"], "until": ahead["until"]}
    whole = await list_scheduled(include=["drafts"], connection_id=str(connection.id), **both)
    assert len(whole["drafts"]) == 2 and "drafts_outside_range" not in whole


async def test_an_empty_queue_says_drafts_wait_unscheduled(db, fake_redis, one):
    """An app that checks only the queue heard "empty" while three drafts waited."""
    from app.mcp.tools_publish import list_scheduled

    user, connection = one
    today = datetime.now(timezone.utc).date()
    ahead = {"since": today.isoformat(), "until": (today + timedelta(days=3)).isoformat()}
    assert "drafts_not_queued" not in await list_scheduled()

    draft = make_post(db, user, content="a draft", social_connection_id=connection.id,
                      event_date=datetime.now(timezone.utc) + timedelta(days=9))
    db.commit()
    for args in ({}, {"status": "all"}, ahead, {"connection_id": str(connection.id)}):
        page = await list_scheduled(**args)
        assert page["items"] == [] and page["drafts_not_queued"] is True, args
    # Not where the drafts are listed anyway, another list is asked, or no draft carries the label.
    for args in ({"include": ["drafts"]}, {"status": "failed"}, {"status": "published"}, {"tag": "none"}):
        assert "drafts_not_queued" not in await list_scheduled(**args), args

    # Several accounts in one list: true when any of them has one.
    make_x_connection(db, user, platform_user_id="2", platform_username="second")
    db.commit()
    merged = await list_scheduled()
    assert len(merged["accounts"]) == 2 and merged["drafts_not_queued"] is True

    # A queue that holds something is its own answer.
    make_scheduled_post(db, user, post=draft, connection=connection, scheduled_at=_BASE)
    db.commit()
    assert "drafts_not_queued" not in await list_scheduled()


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
async def _call(app, method: str, path: str, key: str, json=None, params=None) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        return await client.request(
            method, path, headers={"Authorization": f"Bearer {key}"}, json=json, params=params,
        )


async def test_rest_runs_the_same_operations(fastapi_app, db, fake_redis, store):
    user = make_user(db)
    make_x_connection(db, user, platform_user_id="1", platform_username="me")
    _, key = api_keys.create_key(db, user, name="t085", scopes=[])
    folder = create_folder(db, user.id, None, "Launch")
    make_asset(db, user, store, name="in.png", folder_id=folder.id)

    link = await _call(fastapi_app, "GET", "/api/v1/networks/threads/connect-link", key)
    assert link.status_code == 200, link.text
    assert link.json()["connect_url"].endswith("/settings/channels?connect=threads")
    assert (await _call(fastapi_app, "GET", "/api/v1/networks/myspace/connect-link", key)).status_code == 422

    listed = await _call(fastapi_app, "GET", "/api/v1/media-library", key, params={"folder": "Launch"})
    assert listed.status_code == 200 and [i["file_name"] for i in listed.json()["items"]] == ["in.png"]

    created = await _call(fastapi_app, "POST", "/api/v1/drafts", key, {
        "parts": [{"text": "one"}, {"text": "two", "delay_seconds": 90}], "first_comment": "hi",
    })
    assert created.status_code == 201, created.text
    draft = created.json()["draft"]
    assert draft["first_comment"] == "hi" and draft["parts"][1]["delay_seconds"] == 90

    calendar = await _call(fastapi_app, "GET", "/api/v1/deliveries", key, params={"include": ["drafts"]})
    assert calendar.status_code == 200, calendar.text
    assert [d["id"] for d in calendar.json()["drafts"]] == [draft["id"]]
