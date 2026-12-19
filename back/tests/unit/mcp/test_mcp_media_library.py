"""The media-library tools: list it, attach from it, save to it.

``services/media_library`` is the web app's and its own tests are the
integration ones; these assert what the MCP surface adds — paging and its
cursor, the draft-only and in-flight rules, the platform rules before a copy,
the duplicate answer, the structured ``media_library_full``, scopes and the
audit trail. R2 is the ``store`` dict.
"""

from __future__ import annotations

import uuid

import pytest
from fastmcp.exceptions import ToolError

from app.models.mcp_oauth import McpAuditEvent, McpCallLog
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_media import PostMedia
from app.plans import get_plan
from tests.factories import make_post, make_post_media, make_publish_task, make_thread_post, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import error, make_asset, rows, solo, store  # noqa: F401  (fixture imports)
from tests.unit.mcp.test_mcp_adversarial_qa import wire  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture()
def no_video_read(monkeypatch):
    """A library video's facts are read from R2 by range at attach; not here."""
    monkeypatch.setattr("app.services.media_video.inspect_upload", lambda media, size: False)


# --------------------------------------------------------------------------- #
# list_media_library
# --------------------------------------------------------------------------- #
async def test_list_pages_newest_first_with_usage(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library

    user, connection = solo
    files = [make_asset(db, user, name=f"f{i}.png", age_s=100 - i, size=1000 + i) for i in range(5)]
    post = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, post, asset_id=files[4].id)

    first = await list_media_library(limit=2)
    assert [i["id"] for i in first["items"]] == [str(files[4].id), str(files[3].id)]
    assert first["has_more"] is True and first["total"] == 5
    top = first["items"][0]
    assert top["file_name"] == "f4.png" and top["type"] == "image" and top["size_bytes"] == 1004
    assert top["used_in_posts"] == 1 and top["url"].endswith(files[4].r2_key)
    # Unknown dimensions, length and alt are left out, not null.
    assert not {"width", "height", "duration_seconds", "alt_text"} & set(top)
    assert first["usage"] == {
        "files": 5, "bytes": sum(f.file_size for f in files),
        "max_bytes": get_plan(user.plan).max_library_bytes, "over_limit": False,
    }

    second = await list_media_library(limit=2, cursor=first["next_cursor"])
    third = await list_media_library(limit=2, cursor=second["next_cursor"])
    assert [i["file_name"] for i in second["items"] + third["items"]] == ["f2.png", "f1.png", "f0.png"]
    assert third["has_more"] is False and "next_cursor" not in third


async def test_list_and_save_carry_keep_and_auto_delete(db, fake_redis, solo, store):
    """keep_in_library always; auto_delete_at only when the cleanup will delete
    the file (MediaAssetResponse's semantics, ``media_retention.auto_delete_dates``)."""
    from datetime import datetime, timedelta, timezone

    from app.mcp.tools_media_library import list_media_library, save_media_to_library

    user, connection = solo
    last = datetime.now(timezone.utc) - timedelta(days=2)
    kept = make_asset(db, user, name="kept.png", age_s=30)
    loose = make_asset(db, user, name="loose.png", age_s=20, keep_in_library=False, last_used_at=last)
    held = make_asset(db, user, name="held.png", age_s=10, keep_in_library=False, last_used_at=last)
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")
    make_post_media(db, post, asset_id=held.id)

    by_name = {i["file_name"]: i for i in (await list_media_library())["items"]}
    assert by_name["kept.png"]["keep_in_library"] is True and "auto_delete_at" not in by_name["kept.png"]
    assert by_name["held.png"]["keep_in_library"] is False and "auto_delete_at" not in by_name["held.png"]
    assert by_name["loose.png"]["keep_in_library"] is False
    when = datetime.fromisoformat(by_name["loose.png"]["auto_delete_at"])
    assert abs(when - (last + timedelta(days=user.media_published_retention_days))) < timedelta(seconds=1)

    user.media_published_retention_days = 0
    db.flush()
    never = {i["file_name"]: i for i in (await list_media_library())["items"]}
    assert "auto_delete_at" not in never["loose.png"]

    media = make_post_media(db, post, media_type="video", file_size=5_000_000, file_name="clip.mp4")
    store["objects"][media.r2_key] = media.file_size
    saved = (await save_media_to_library(media_id=str(media.id)))["asset"]
    assert saved["keep_in_library"] is True and "auto_delete_at" not in saved
    assert db.get(MediaAsset, loose.id).keep_in_library is False


async def test_list_filters_by_name_and_hides_others_and_deleted(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library

    user, _connection = solo
    make_asset(db, user, name="cat-1.png", alt="A cat", width=8, height=6)
    make_asset(db, user, name="dog.png")
    make_asset(db, user, name="cat-gone.png", deleted=True)
    make_asset(db, make_user(db), name="cat-theirs.png")

    page = await list_media_library(q="cat")
    assert [i["file_name"] for i in page["items"]] == ["cat-1.png"]
    assert page["items"][0]["alt_text"] == "A cat" and page["items"][0]["width"] == 8
    assert page["total"] == 1 and page["usage"]["files"] == 2


async def test_a_forged_or_foreign_cursor_is_bad_cursor(db, fake_redis, solo, store):
    from app.mcp.cursors import encode_cursor
    from app.mcp.tools_media_library import list_media_library

    user, _connection = solo
    for i in range(3):
        make_asset(db, user, name=f"cat{i}.png", age_s=i)
    page = await list_media_library(q="cat", limit=1)
    for cursor, q in (
        ("not-a-cursor", None),
        (encode_cursor({"o": -1}), None),
        (encode_cursor({"o": True}), None),
        (encode_cursor({"o": 10**30}), None),
        # Issued for q="cat": another search's page would skip or repeat.
        (page["next_cursor"], "dog"),
        (page["next_cursor"], None),
    ):
        with pytest.raises(ToolError) as raised:
            await list_media_library(q=q, cursor=cursor)
        assert error(raised)["code"] == "bad_cursor"


def _filter_library(db, user, connection):
    """Four files: unused upload, AI image on an X draft,
    a video from a post on a published Bluesky post, a chat image on a
    scheduled X post; sizes and names apart so every sort reads."""
    from tests.factories.connections import make_bluesky_connection

    bsky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    files = {
        "upload": make_asset(db, user, name="b-upload.png", size=300, age_s=40, source="upload"),
        "ai": make_asset(db, user, name="d-ai.png", size=100, age_s=30, source="ai"),
        "post": make_asset(db, user, name="a-clip.mp4", media_type="video", size=900, age_s=20, source="post"),
        "chat": make_asset(db, user, name="c-chat.png", size=500, age_s=10, source="chat"),
    }
    for key, status, account in (
        ("ai", "draft", connection), ("post", "archived", bsky), ("chat", "scheduled", connection),
    ):
        post = make_post(db, user, social_connection_id=account.id, status=status)
        make_post_media(db, post, asset_id=files[key].id)
    return files, bsky


async def test_list_filters_by_type_use_account_and_source(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library

    user, connection = solo
    files, bsky = _filter_library(db, user, connection)
    make_asset(db, make_user(db), name="theirs.png", source="ai")

    async def names(**kw):
        page = await list_media_library(**kw)
        assert page["total"] == len(page["items"])
        return {i["file_name"] for i in page["items"]}

    assert await names(used_in=["unused"]) == {"b-upload.png"}
    # Several values of one filter: any of them.
    assert await names(used_in=["draft", "published"]) == {"d-ai.png", "a-clip.mp4"}
    assert await names(source=["ai"], type="image") == {"d-ai.png"}
    assert await names(source=["ai", "chat"]) == {"d-ai.png", "c-chat.png"}
    assert await names(type="video") == {"a-clip.mp4"}
    assert await names(connection_ids=[str(bsky.id)]) == {"a-clip.mp4"}
    assert await names(connection_ids=[str(connection.id), str(bsky.id)]) == {"d-ai.png", "a-clip.mp4", "c-chat.png"}
    # Filters combine: on X and scheduled.
    assert await names(connection_ids=[str(connection.id)], used_in=["scheduled"]) == {"c-chat.png"}
    # Each item says how it arrived.
    by_name = {i["file_name"]: i for i in (await list_media_library())["items"]}
    assert {n: i["source"] for n, i in by_name.items()} == {
        "b-upload.png": "upload", "d-ai.png": "ai", "a-clip.mp4": "post", "c-chat.png": "chat",
    }


async def test_list_sorts(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library

    user, connection = solo
    _filter_library(db, user, connection)

    async def order(sort):
        return [i["file_name"] for i in (await list_media_library(sort=sort))["items"]]

    assert await order(None) == await order("newest") == ["c-chat.png", "a-clip.mp4", "d-ai.png", "b-upload.png"]
    assert await order("oldest") == ["b-upload.png", "d-ai.png", "a-clip.mp4", "c-chat.png"]
    assert await order("largest") == ["a-clip.mp4", "c-chat.png", "b-upload.png", "d-ai.png"]
    assert await order("name") == ["a-clip.mp4", "b-upload.png", "c-chat.png", "d-ai.png"]


async def test_another_users_or_unknown_account_is_not_found(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library
    from tests.factories import make_x_connection

    user, connection = solo
    _filter_library(db, user, connection)
    theirs = make_x_connection(db, make_user(db), platform_user_id="2", platform_username="them")
    for ids in ([str(theirs.id)], [str(connection.id), str(uuid.uuid4())]):
        with pytest.raises(ToolError) as raised:
            await list_media_library(connection_ids=ids)
        assert error(raised)["code"] == "not_found"
    with pytest.raises(ToolError) as raised:
        await list_media_library(connection_ids=["not-an-id"])
    assert error(raised)["code"] == "invalid_argument"


async def test_a_cursor_is_bound_to_its_filters_and_sort(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import list_media_library

    user, connection = solo
    files, bsky = _filter_library(db, user, connection)
    both = [str(connection.id), str(bsky.id)]
    first = await list_media_library(connection_ids=both, sort="largest", limit=1)
    assert first["has_more"] is True and first["total"] == 3
    # The same set in another order is the same listing.
    second = await list_media_library(connection_ids=both[::-1], sort="largest", limit=1, cursor=first["next_cursor"])
    assert [i["file_name"] for i in first["items"] + second["items"]] == ["a-clip.mp4", "c-chat.png"]
    for other in (
        {"connection_ids": both},
        {"connection_ids": both, "sort": "name"},
        {"connection_ids": [str(bsky.id)], "sort": "largest"},
        {"connection_ids": both, "sort": "largest", "type": "image"},
        {"connection_ids": both, "sort": "largest", "used_in": ["draft"]},
        {"connection_ids": both, "sort": "largest", "source": ["ai"]},
        {"sort": "largest"},
    ):
        with pytest.raises(ToolError) as raised:
            await list_media_library(limit=1, cursor=first["next_cursor"], **other)
        assert error(raised)["code"] == "bad_cursor", other


async def test_a_wrong_filter_value_is_refused_on_the_wire(db, wire):
    from tests.unit.mcp.test_mcp_adversarial_qa import call

    for arguments in ({"sort": "biggest"}, {"used_in": ["nowhere"]}, {"source": ["camera"]}, {"type": "gif"}):
        failed, response = await call(wire, "list_media_library", arguments)
        assert failed and "invalid_argument" in response, (arguments, response)


async def test_a_read_only_grant_lists_but_cannot_attach_or_save(db, monkeypatch, fake_redis, store):
    from app.mcp.tools_media_library import (
        attach_media_from_library,
        list_media_library,
        save_media_to_library,
    )

    user = make_user(db)
    asset = make_asset(db, user, store)
    post = make_post(db, user)
    media = make_post_media(db, post)
    as_caller(monkeypatch, db, user, scopes=["postory:read"])

    assert [i["id"] for i in (await list_media_library())["items"]] == [str(asset.id)]
    for call in (
        attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id)),
        save_media_to_library(media_id=str(media.id)),
    ):
        with pytest.raises(ToolError) as raised:
            await call
        assert error(raised)["code"] in {"insufficient_scope", "scope_required"}
    assert rows(db, post) == [media]


# --------------------------------------------------------------------------- #
# attach_media_from_library
# --------------------------------------------------------------------------- #
async def test_attach_copies_the_file_onto_part_one_and_audits(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library, list_media_library

    user, connection = solo
    asset = make_asset(db, user, store, name="sunset.png", alt="A red sunset")
    post = make_post(db, user, social_connection_id=connection.id)

    body = await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id))

    (row,) = rows(db, post)
    assert body["media"]["id"] == str(row.id) and body["media"]["part"] == 1
    assert "duplicate" not in body["media"]
    assert body["media"]["alt_text"] == "A red sunset"  # the file's own alt
    assert body["draft"]["parts"][0]["media_ids"] == [str(row.id)]
    assert row.asset_id == asset.id and row.segment_id is None and row.r2_key == asset.r2_key
    assert store["objects"] == {row.r2_key: asset.file_size}
    assert asset.r2_key in store["library"]  # the library keeps its file
    assert (await list_media_library())["items"][0]["used_in_posts"] == 1

    db.expire_all()
    event = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "attach_media_from_library").one()
    assert event.status == "ok" and event.target_post_id == post.id
    assert db.query(McpCallLog).filter(McpCallLog.tool == "attach_media_from_library").count() == 1


async def test_attach_lands_on_a_later_part_with_its_own_alt(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    asset = make_asset(db, user, store, alt="The file's alt")
    post = make_thread_post(db, user, parts=["one", "two"], social_connection_id=connection.id)
    segment = sorted(post.segments, key=lambda s: s.position)[0]

    body = await attach_media_from_library(
        post_id=str(post.id), asset_id=str(asset.id), part=2, alt_text="A dog asleep",
    )

    assert body["media"]["part"] == 2 and body["media"]["alt_text"] == "A dog asleep"
    (row,) = rows(db, post)
    assert row.segment_id == segment.id and row.alt_text == "A dog asleep"
    db.expire_all()
    assert db.get(MediaAsset, asset.id).alt_text == "The file's alt"


async def test_the_same_file_on_the_same_part_is_a_duplicate(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    asset = make_asset(db, user, store)
    post = make_thread_post(db, user, parts=["one", "two"], social_connection_id=connection.id)

    first = await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id))
    again = await attach_media_from_library(
        post_id=str(post.id), asset_id=str(asset.id), alt_text="Not taken",
    )
    assert again["media"]["duplicate"] is True and again["media"]["id"] == first["media"]["id"]
    assert len(rows(db, post)) == 1 and len(store["objects"]) == 1
    # The existing attachment keeps its alt: `alt_text` on a duplicate is not applied.
    assert again["media"]["alt_text"] is None and rows(db, post)[0].alt_text is None

    # Another part is another attachment.
    other = await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id), part=2)
    assert "duplicate" not in other["media"] and len(rows(db, post)) == 2


async def test_replace_media_id_takes_that_attachments_part_and_position(db, fake_redis, solo, store):
    """The chat card's Replace over MCP (a drawn image has its library copy)."""
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    first, second, new = (make_asset(db, user, store, name=f"{n}.png") for n in ("a", "b", "c"))
    post = make_thread_post(db, user, parts=["one", "two"], social_connection_id=connection.id)
    ids = [(await attach_media_from_library(post_id=str(post.id), asset_id=str(a.id), part=2))["media"]["id"]
           for a in (first, second)]

    body = await attach_media_from_library(post_id=str(post.id), asset_id=str(new.id), replace_media_id=ids[0])

    assert body["media"]["part"] == 2 and body["media"]["replaced"] is True
    assert body["draft"]["parts"][1]["media_ids"] == [body["media"]["id"], ids[1]]
    # The same call again (its answer lost) changes nothing.
    again = await attach_media_from_library(post_id=str(post.id), asset_id=str(new.id), replace_media_id=ids[0])
    assert again["media"]["duplicate"] is True and len(rows(db, post)) == 2

    # Not an attachment of this draft: refused, nothing changed.
    other = make_post(db, user, social_connection_id=connection.id)
    theirs = await attach_media_from_library(post_id=str(other.id), asset_id=str(first.id))
    for wrong in (theirs["media"]["id"], str(uuid.uuid4())):
        with pytest.raises(ToolError) as raised:
            await attach_media_from_library(post_id=str(post.id), asset_id=str(first.id), replace_media_id=wrong)
        assert error(raised)["code"] == "media_not_found"
    assert len(rows(db, post)) == 2


async def test_a_full_part_still_takes_a_replace(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    ids = [(await attach_media_from_library(post_id=str(post.id), asset_id=str(make_asset(db, user, store).id)))["media"]["id"]
           for _ in range(4)]
    body = await attach_media_from_library(
        post_id=str(post.id), asset_id=str(make_asset(db, user, store).id), replace_media_id=ids[2])
    assert body["draft"]["parts"][0]["media_ids"] == [*ids[:2], body["media"]["id"], ids[3]]


@pytest.mark.parametrize("status", ["scheduled", "archived"])
async def test_only_a_draft_takes_a_library_file(db, fake_redis, solo, store, status):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    asset = make_asset(db, user, store)
    post = make_post(db, user, social_connection_id=connection.id, status=status)

    with pytest.raises(ToolError):
        await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id))
    assert rows(db, post) == [] and store["objects"] == {asset.r2_key: asset.file_size}


async def test_attach_is_refused_mid_publish(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    asset = make_asset(db, user, store)
    post = make_post(db, user, social_connection_id=connection.id)
    make_publish_task(db, user, post_id=post.id, connection=connection, status="pending")

    with pytest.raises(ToolError) as raised:
        await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id))
    assert error(raised)["code"] == "delivery_publishing"
    assert rows(db, post) == [] and store["objects"] == {asset.r2_key: asset.file_size}


async def test_a_part_that_does_not_exist_is_out_of_range(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    asset = make_asset(db, user, store)
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id), part=3)
    assert error(raised)["code"] == "part_out_of_range"


async def test_a_foreign_deleted_or_unknown_file_is_media_not_found(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    for asset_id in (
        make_asset(db, make_user(db), store).id,
        make_asset(db, user, store, deleted=True).id,
        uuid.uuid4(),
    ):
        with pytest.raises(ToolError) as raised:
            await attach_media_from_library(post_id=str(post.id), asset_id=str(asset_id))
        body = error(raised)
        assert body["code"] == "media_not_found" and "list_media_library" in body["hint"]
    assert rows(db, post) == []


async def test_a_full_part_or_a_mix_is_refused_before_copying(db, fake_redis, solo, store, no_video_read):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    for i in range(20):
        make_post_media(db, post, position=i)
    image = make_asset(db, user, store)
    with pytest.raises(ToolError) as full:
        await attach_media_from_library(post_id=str(post.id), asset_id=str(image.id))
    assert error(full)["code"] == "validation_failed"

    mixed = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, mixed)
    video = make_asset(db, user, store, name="clip.mp4", media_type="video", size=5_000_000)
    with pytest.raises(ToolError) as mix:
        await attach_media_from_library(post_id=str(mixed.id), asset_id=str(video.id))
    assert error(mix)["code"] == "validation_failed"
    assert set(store["objects"]) == {image.r2_key, video.r2_key} and len(rows(db, post)) == 20 and len(rows(db, mixed)) == 1


async def test_a_video_over_the_platform_cap_is_refused(db, fake_redis, solo, store, no_video_read):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    big = make_asset(db, user, store, name="long.mp4", media_type="video", size=600 * 1024 * 1024)
    with pytest.raises(ToolError) as raised:
        await attach_media_from_library(post_id=str(post.id), asset_id=str(big.id))
    assert error(raised)["code"] == "validation_failed"
    assert rows(db, post) == []


async def test_per_post_cap_applies_and_reuse_takes_no_upload_allowance(db, monkeypatch, fake_redis, solo, store):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    asset = make_asset(db, user, store)
    post = make_thread_post(db, user, parts=["one", "two", "three"], social_connection_id=connection.id)
    segments = sorted(post.segments, key=lambda s: s.position)
    make_post_media(db, post)
    make_post_media(db, post, segment_id=segments[0].id)
    monkeypatch.setattr("app.services.media.MAX_MEDIA_PER_THREAD_POST", 2)
    with pytest.raises(ToolError) as capped:
        await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id), part=3)
    assert error(capped)["code"] == "validation_failed"
    assert len(rows(db, post)) == 2

    monkeypatch.setattr("app.services.media.MAX_MEDIA_PER_THREAD_POST", 100)
    monkeypatch.setattr("app.services.media_quota.daily_upload_bytes_limit", lambda user: 1)
    await attach_media_from_library(post_id=str(post.id), asset_id=str(asset.id), part=3)
    assert len(rows(db, post)) == 3 and store["objects"] == {asset.r2_key: asset.file_size}


async def test_attaching_a_large_library_asset_is_free(db, fake_redis, solo, store, no_video_read):
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    video = make_asset(db, user, store, name="clip.mp4", media_type="video",
                       size=150 * 1024 * 1024)
    post = make_post(db, user, social_connection_id=connection.id)

    await attach_media_from_library(post_id=str(post.id), asset_id=str(video.id))
    db.expire_all()
    assert db.get(Post, post.id).media_fee_charged_at is None


# --------------------------------------------------------------------------- #
# save_media_to_library
# --------------------------------------------------------------------------- #
async def test_save_puts_a_video_in_the_library_once(db, fake_redis, solo, store):
    from app.mcp.tools_media_library import save_media_to_library

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post, media_type="video", file_size=5_000_000, file_name="clip.mp4")
    store["objects"][media.r2_key] = media.file_size

    body = await save_media_to_library(media_id=str(media.id))
    asset = db.get(MediaAsset, uuid.UUID(body["asset"]["id"]))
    assert body["duplicate"] is False and body["asset"]["type"] == "video"
    assert body["asset"]["used_in_posts"] == 1
    assert body["usage"]["files"] == 1 and body["usage"]["bytes"] == 5_000_000
    assert store["library"] == {asset.r2_key: 5_000_000}

    again = await save_media_to_library(media_id=str(media.id))
    assert again["asset"]["id"] == body["asset"]["id"] and len(store["library"]) == 1


async def test_save_of_bytes_already_there_links_them(db, monkeypatch, fake_redis, solo, store):
    from app.mcp.tools_media_library import save_media_to_library

    user, connection = solo
    existing = make_asset(db, user, store, size=12_345, content_etag="same-bytes")
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post, file_size=12_345)
    monkeypatch.setattr(
        "app.services.r2_storage.head_object",
        lambda key, bucket=None: {"ContentLength": 12_345, "ETag": '"same-bytes"'},
    )

    body = await save_media_to_library(media_id=str(media.id))
    assert body["duplicate"] is True and body["asset"]["id"] == str(existing.id)
    assert body["usage"]["files"] == 1 and len(store["library"]) == 1

    # Already joined: saving it again answers the same file, not a duplicate.
    again = await save_media_to_library(media_id=str(media.id))
    assert again["duplicate"] is False and again["asset"]["id"] == str(existing.id)


async def test_another_users_attachment_is_media_not_found(db, monkeypatch, fake_redis, solo, store):
    from app.mcp.tools_media_library import save_media_to_library

    stranger = make_user(db)
    theirs = make_post_media(db, make_post(db, stranger))
    with pytest.raises(ToolError) as raised:
        await save_media_to_library(media_id=str(theirs.id))
    body = error(raised)
    assert body["code"] == "media_not_found" and "get_draft" in body["hint"]
    assert store["library"] == {}


# --------------------------------------------------------------------------- #
# what the descriptions promise, and what get_draft reads back (qa follow-up)
# --------------------------------------------------------------------------- #
async def test_the_descriptions_state_the_duplicate_facts():
    from app.mcp.server import mcp

    tools = {tool.name: " ".join(tool.description.split()) for tool in await mcp.list_tools()}
    assert "its alt unchanged even when `alt_text` is given" in tools["attach_media_from_library"]
    save = tools["save_media_to_library"]
    assert "matched a file already in the library, which it joined" in save
    assert "answers its file with `duplicate: false`" in save


async def test_get_draft_reads_each_attachments_alt_back(db, fake_redis, solo, store):
    from app.mcp.tools_drafts import get_draft
    from app.mcp.tools_media_library import attach_media_from_library

    user, connection = solo
    inherited = make_asset(db, user, store, name="a.png", alt="The file's alt")
    own = make_asset(db, user, store, name="b.png", alt="The file's alt too")
    bare = make_asset(db, user, store, name="c.png")
    post = make_thread_post(db, user, parts=["one", "two"], social_connection_id=connection.id)

    await attach_media_from_library(post_id=str(post.id), asset_id=str(inherited.id))
    await attach_media_from_library(post_id=str(post.id), asset_id=str(own.id), alt_text="Set here")
    await attach_media_from_library(post_id=str(post.id), asset_id=str(bare.id), part=2)

    parts = (await get_draft(post_id=str(post.id)))["draft"]["parts"]
    assert [m.get("alt_text") for m in parts[0]["media"]] == ["The file's alt", "Set here"]
    # No alt: the key is absent, not null.
    assert "alt_text" not in parts[1]["media"][0] and len(parts[1]["media"]) == 1


async def test_an_image_attached_by_url_lists_its_size_in_the_library(db, monkeypatch, fake_redis, solo, store):
    from app.mcp.media_bodies import Fetched
    from app.mcp.tools_media import attach_media_from_url
    from app.mcp.tools_media_library import list_media_library
    from tests.unit.mcp._media_support import IMAGE_URL, encoded

    fetched = Fetched(data=encoded("PNG", (12, 7)), mime="image/png", ext="png", width=12, height=7)
    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", lambda url, **kw: fetched)
    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)

    await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)

    db.expire_all()
    (row,) = rows(db, post)
    assert (row.width, row.height) == (12, 7)
    (item,) = (await list_media_library())["items"]
    assert item["id"] == str(row.asset_id) and (item["width"], item["height"]) == (12, 7)
