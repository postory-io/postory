"""The media tools: what an AI app may put on a draft, and what it may not.

``attach_media_from_url`` is the web's own upload path with the browser's step
done server-side, so these assert what makes it one row and one object: the row
is claimed through ``media.request_upload`` (so its caps and the rolling byte
quota judge true values) and a failure after that leaves no orphan object and
no invisible pending row. Plus the two rules a media mutation must state
separately — draft-only AND no delivery in flight — because a post with a
``pending`` direct publish is still a draft.

The download itself is ``test_mcp_media_fetch.py``; here it is faked, so a
"refused before any fetch" case is provable rather than assumed. No R2 either:
the storage calls become an in-memory object store, so no test depends on the
stack's R2 credentials — the storage-down cases patch the client to fail.
"""

from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

from app.config import settings
from app.models.mcp_oauth import McpAuditEvent
from tests.factories import (
    make_post,
    make_post_media,
    make_publish_task,
    make_thread_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import (  # noqa: F401  (fixture imports)
    CONNECTED_AT as _CONNECTED_AT,
    IMAGE_URL,
    encoded as _encoded,
    error as _error,
    rows as _rows,
    solo,
    store,
)

pytestmark = pytest.mark.db


# --------------------------------------------------------------------------- #
# The attach
# --------------------------------------------------------------------------- #
@pytest.fixture()
def fetched(monkeypatch):
    """``fetch_media`` without egress. Records the URLs it was asked for, so a
    "refused before any fetch" case is provable rather than assumed."""
    from app.mcp.media_bodies import Fetched

    asked: list[str] = []
    data = _encoded("PNG")
    result = Fetched(data=data, mime="image/png", ext="png", width=8, height=8)

    def fake(url: str, **kwargs):
        asked.append(url)
        return result

    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", fake)
    return asked, result


async def test_attach_stores_one_row_and_one_object(db, fake_redis, solo, store, fetched):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, image = fetched
    post = make_post(db, user, social_connection_id=connection.id)

    body = await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)

    assert asked == [IMAGE_URL]
    media = body["media"]
    # The sniffed type wins over the `.jpg` URL, in the row AND in the R2 key.
    assert media["mime_type"] == "image/png"
    assert media["file_name"] == "photo.png"
    assert media["size_bytes"] == len(image.data)
    assert media["part"] == 1
    assert list(store["objects"].values()) == [len(image.data)]
    assert next(iter(store["objects"])).endswith(".png")

    rows = _rows(db, post)
    assert [(r.status, r.segment_id) for r in rows] == [("uploaded", None)]
    # The draft comes back with the attachment on part 1, so the agent can see
    # where it landed without a second call. Lean, like every write: media_ids,
    # not the rich per-part `media` block, and no echo of the copy.
    assert body["draft"]["parts"][0]["media_ids"] == [str(rows[0].id)]
    assert "media" not in body["draft"]["parts"][0]
    assert "text" not in body["draft"]["parts"][0]
    # The trail carries the host and a hash of the bytes — never the URL.
    db.expire_all()
    event = (
        db.query(McpAuditEvent)
        .filter(McpAuditEvent.tool == "attach_media_from_url")
        .one()
    )
    assert event.status == "ok"
    assert event.args_summary["url_host"] == "cdn.example.com"
    assert event.args_summary["content_sha"] == image.sha256
    assert "url" not in event.args_summary and "content_sha" not in body


async def test_attach_lands_on_a_later_thread_part(db, fake_redis, solo, store, fetched):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_thread_post(
        db, user, parts=["one", "two"], social_connection_id=connection.id
    )
    segment = sorted(post.segments, key=lambda s: s.position)[0]

    body = await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL, part=2)

    assert body["media"]["part"] == 2
    assert [r.segment_id for r in _rows(db, post)] == [segment.id]


async def test_a_part_that_does_not_exist_is_out_of_range(db, fake_redis, solo, store, fetched):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL, part=3)
    assert _error(raised)["code"] == "part_out_of_range"
    assert asked == [] and _rows(db, post) == []


async def test_an_image_past_twenty_is_refused_before_any_fetch(db, fake_redis, solo, store, fetched):
    """X allows 20 images per part, and the rule runs BEFORE the download so
    the 21st costs no egress."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    post = make_post(db, user, social_connection_id=connection.id)
    for position in range(20):
        make_post_media(db, post, position=position, user_id=user.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)
    assert _error(raised)["code"] == "validation_failed"
    assert asked == []
    assert len(_rows(db, post)) == 20


async def test_a_gif_cannot_join_images_once_the_bytes_are_known(
    db, fake_redis, solo, store, monkeypatch,
):
    """The pre-fetch check assumes a plain image; only the sniffed type can tell
    a GIF, so the rule is re-run after the download."""
    from app.mcp.media_bodies import Fetched
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    make_post_media(db, post, user_id=user.id)
    monkeypatch.setattr(
        "app.mcp.media_fetch.fetch_media",
        lambda url, **kwargs: Fetched(
            data=_encoded("GIF"), mime="image/gif", ext="gif", width=8, height=8
        ),
    )

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)
    assert _error(raised)["code"] == "validation_failed"
    # Refused after the fetch, but still before any row or object was claimed.
    assert len(_rows(db, post)) == 1 and store["objects"] == {}


async def test_attach_is_refused_while_a_direct_publish_is_pending(
    db, fake_redis, solo, store, fetched,
):
    """The status rule cannot catch this: the post is STILL a draft, and this is
    exactly the window in which the publisher reads its media set."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    post = make_post(db, user, social_connection_id=connection.id)
    make_publish_task(db, user, post_id=post.id, connection=connection, status="pending")

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)
    assert _error(raised)["code"] == "delivery_publishing"
    assert asked == [] and _rows(db, post) == []


async def test_attach_is_refused_on_a_scheduled_post(db, fake_redis, solo, store, fetched):
    """And this is the half the in-flight check cannot catch: a queued web
    schedule has no in-flight row, and a drafts-scope agent must not be able to
    change what it will deliver."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id, status="scheduled")

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)
    body = _error(raised)
    assert body["code"] == "conflict" and "cancel_scheduled" in body["hint"]


@pytest.mark.parametrize(
    "value",
    [
        "sandbox:/mnt/data/a.png",
        "file:///tmp/a.png",
        "/Users/x/a.png",
        "data:image/png;base64,AAAA",
        "a.png",
    ],
)
async def test_a_value_that_is_not_a_web_link_gets_its_own_refusal(
    db, fake_redis, solo, store, fetched, value
):
    """What a chat app's model invents for an image pasted into the chat — it
    has no URL — is told so, not ``private_address``, before any fetch."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=value)
    body = _error(raised)
    assert body["code"] == "not_a_web_url"
    assert "https://" in body["hint"]
    assert value not in body["message"] and value not in body["hint"]
    assert asked == [] and _rows(db, post) == []


async def test_an_http_link_is_still_private_address(
    db, fake_redis, solo, store, monkeypatch
):
    """``http://`` IS a web link: it passes the shape check and is refused by
    the SSRF veto, with no request made."""
    import httpx

    from app.mcp.media_fetch import refuse_non_web_url
    from app.mcp.tools_media import attach_media_from_url
    from app.utils import url_safety

    refuse_non_web_url("  HTTPS://cdn.example.com/a.png")  # case, whitespace
    requested: list = []
    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: ["93.184.216.34"])
    monkeypatch.setattr(
        "app.mcp.media_fetch.pinned_transport_sync",
        lambda pin: httpx.MockTransport(
            lambda request: requested.append(request) or httpx.Response(500)
        ),
    )
    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url="http://example.com/a.png")
    assert _error(raised)["code"] == "private_address"
    assert requested == [] and _rows(db, post) == []


async def test_a_postory_media_url_is_copied_not_downloaded(
    db, fake_redis, solo, store, fetched, monkeypatch
):
    """How an agent reuses one image across drafts: no egress, still quota-counted."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    monkeypatch.setattr(settings, "r2_public_url", "https://media.postory.test")
    source_post = make_post(db, user, social_connection_id=connection.id)
    source = make_post_media(db, source_post, user_id=user.id)
    store["objects"][source.r2_key] = source.file_size

    post = make_post(db, user, social_connection_id=connection.id)
    body = await attach_media_from_url(
        post_id=str(post.id),
        url=f"https://media.postory.test/{source.r2_key}",
    )

    assert asked == []
    new_key = next(iter(_rows(db, post))).r2_key
    assert store["objects"][new_key] == source.file_size
    assert body["media"]["size_bytes"] == source.file_size
    # A copy has no bytes of ours to hash, so the trail records only the host.
    db.expire_all()
    summary = (
        db.query(McpAuditEvent)
        .filter(McpAuditEvent.tool == "attach_media_from_url")
        .one()
    ).args_summary
    assert summary["url_host"] == "media.postory.test"
    assert "content_sha" not in summary


async def test_a_postory_video_url_is_copied_as_a_video(
    db, fake_redis, solo, store, fetched, monkeypatch
):
    """The copy shortcut holds for a video: same row type, same MIME, no fetch."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    monkeypatch.setattr(settings, "r2_public_url", "https://media.postory.test")
    source_post = make_post(db, user, social_connection_id=connection.id)
    source = make_post_media(
        db, source_post, user_id=user.id, media_type="video", file_size=2_000_000
    )
    store["objects"][source.r2_key] = source.file_size

    post = make_post(db, user, social_connection_id=connection.id)
    body = await attach_media_from_url(
        post_id=str(post.id), url=f"https://media.postory.test/{source.r2_key}"
    )

    assert asked == []
    [row] = _rows(db, post)
    assert (row.media_type, row.mime_type, row.status) == ("video", "video/mp4", "uploaded")
    assert row.r2_key.endswith(".mp4")
    assert store["objects"][row.r2_key] == source.file_size
    assert body["media"]["type"] == "video"


async def test_someone_elses_r2_url_is_not_a_copy_source(
    db, fake_redis, solo, store, fetched, monkeypatch
):
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    asked, _image = fetched
    monkeypatch.setattr(settings, "r2_public_url", "https://media.postory.test")
    stranger = make_user(db)
    stranger_post = make_post(db, stranger)
    theirs = make_post_media(db, stranger_post, user_id=stranger.id)

    post = make_post(db, user, social_connection_id=connection.id)
    await attach_media_from_url(
        post_id=str(post.id), url=f"https://media.postory.test/{theirs.r2_key}"
    )
    # Fetched over the public internet like any other URL — never copied.
    assert asked == [f"https://media.postory.test/{theirs.r2_key}"]


async def test_a_failed_confirm_leaves_no_object_and_no_row(
    db, fake_redis, solo, store, fetched, monkeypatch
):
    """Compensation: the pending row would otherwise be invisible to the user
    and still count against their rolling upload quota."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    # The object landed; the confirm cannot see it.
    monkeypatch.setattr("app.services.media.head_object", lambda key: None)

    with pytest.raises(ToolError):
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)

    assert _rows(db, post) == []
    assert len(store["deleted"]) == 1 and store["objects"] == {}


async def test_storage_down_at_the_presign_is_retryable_and_leaves_no_row(
    db, fake_redis, solo, fetched, monkeypatch
):
    """Live 2026-09-13: ``request_upload`` commits the row and THEN presigns, so
    an R2 client that cannot be built raised past a committed row and surfaced
    as ``internal_error``. No ``store`` fixture here — the real presign runs."""
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    built: list[bool] = []

    def no_client():
        built.append(True)
        raise RuntimeError("R2 credentials not configured")

    monkeypatch.setattr("app.services.r2_storage.get_r2_client", no_client)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)

    body = _error(raised)
    assert body["code"] == "storage_unavailable"
    assert "nothing was attached" in body["message"]
    assert _rows(db, post) == []
    # Only the presign reached for storage: no object was written, so the
    # compensation does not try to delete one.
    assert built == [True]


async def test_storage_down_at_the_upload_leaves_no_object_and_no_row(
    db, fake_redis, solo, store, fetched, monkeypatch
):
    from botocore.exceptions import EndpointConnectionError

    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)

    def unreachable(key, data, content_type):
        raise EndpointConnectionError(endpoint_url="https://r2.invalid")

    monkeypatch.setattr("app.services.r2_storage.upload_bytes", unreachable)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)

    assert _error(raised)["code"] == "storage_unavailable"
    assert _rows(db, post) == []
    assert len(store["deleted"]) == 1


# --------------------------------------------------------------------------- #
# remove_media
# --------------------------------------------------------------------------- #
async def test_remove_media_drops_one_attachment(db, fake_redis, solo, store):
    from app.mcp.tools_media import remove_media

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    first = make_post_media(db, post, position=0, user_id=user.id)
    second = make_post_media(db, post, position=1, user_id=user.id)

    body = await remove_media(post_id=str(post.id), media_id=str(first.id))

    assert body["removed"] == {"id": str(first.id)}
    assert store["deleted"] == [first.r2_key]
    assert [row.id for row in _rows(db, post)] == [second.id]


async def test_remove_media_refuses_a_mismatched_pair(db, fake_redis, solo, store):
    """``delete_media`` checks ownership only, so without the post assertion a
    mismatched pair would delete media off a post whose status and in-flight
    state were never checked."""
    from app.mcp.tools_media import remove_media

    user, connection = solo
    other = make_post(db, user, social_connection_id=connection.id, status="archived")
    media = make_post_media(db, other, user_id=user.id)
    post = make_post(db, user, social_connection_id=connection.id)

    with pytest.raises(ToolError) as raised:
        await remove_media(post_id=str(post.id), media_id=str(media.id))
    assert _error(raised)["code"] == "not_found"
    assert store["deleted"] == [] and len(_rows(db, other)) == 1


async def test_remove_media_is_refused_mid_publish(db, fake_redis, solo, store):
    from app.mcp.tools_media import remove_media

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post, user_id=user.id)
    make_publish_task(db, user, post_id=post.id, connection=connection, status="pending")

    with pytest.raises(ToolError) as raised:
        await remove_media(post_id=str(post.id), media_id=str(media.id))
    assert _error(raised)["code"] == "delivery_publishing"
    assert store["deleted"] == [] and len(_rows(db, post)) == 1


async def test_another_users_media_is_not_found(db, monkeypatch, fake_redis, solo, store):
    from app.mcp.tools_media import remove_media

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)
    media = make_post_media(db, post, user_id=user.id)

    stranger = make_user(db)
    make_x_connection(
        db, stranger, platform_user_id="9", platform_username="stranger",
        created_at=_CONNECTED_AT,
    )
    as_caller(monkeypatch, db, stranger)
    with pytest.raises(ToolError) as raised:
        await remove_media(post_id=str(post.id), media_id=str(media.id))
    assert _error(raised)["code"] == "not_found"
    assert store["deleted"] == []


# --------------------------------------------------------------------------- #
# Nothing is locked across the network (F22)
# --------------------------------------------------------------------------- #
async def test_the_download_runs_with_no_transaction_of_ours_open(
    db, fake_redis, solo, store, monkeypatch
):
    """The whole attach used to run inside ``get_post(for_update=True)``.

    The post, its segments and its media were therefore held FOR UPDATE for the
    length of a remote download — up to ``media_fetch.TOTAL_DEADLINE_S``, 18 s —
    against the owner's own web session and against every other writer. The
    rules now run twice: unlocked before the fetch, and again under the lock
    after it (``services/posts/media_from_url``). An open transaction is the
    thing that holds a lock, so that is what this asserts.
    """
    import app.database as db_module
    from app.mcp.media_bodies import Fetched
    from app.mcp.tools_media import attach_media_from_url

    user, connection = solo
    post = make_post(db, user, social_connection_id=connection.id)

    opened: list = []
    make_session = db_module.SessionLocal

    def factory():
        session = make_session()
        opened.append(session)
        return session

    monkeypatch.setattr(db_module, "SessionLocal", factory)

    seen: dict = {}

    def fake(url: str, **kwargs):
        # ``media_ops.attach`` opens the last session before this point.
        seen["in_transaction"] = opened[-1].in_transaction()
        return Fetched(data=_encoded("PNG"), mime="image/png", ext="png",
                       width=8, height=8)

    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", fake)

    body = await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL)

    assert seen["in_transaction"] is False
    # And the attach still lands: the locked re-read after the fetch is what
    # actually decides, so the result is unchanged.
    assert body["media"]["part"] == 1
    assert [(r.status, r.segment_id) for r in _rows(db, post)] == [("uploaded", None)]


async def test_a_part_deleted_during_the_download_is_refused_not_orphaned(
    db, fake_redis, solo, store, monkeypatch
):
    """The draft can change while the bytes are in flight — it is unlocked now.

    So the part is resolved a second time under the lock. Without that, the
    ``segment_id`` claimed for a segment that no longer exists reaches the
    INSERT and fails on the foreign key, with the download already paid for and
    an opaque error for the agent.
    """
    from app.mcp.media_bodies import Fetched
    from app.mcp.tools_media import attach_media_from_url
    from app.models.post_segment import PostSegment

    user, connection = solo
    post = make_thread_post(
        db, user, parts=["one", "two"], social_connection_id=connection.id
    )
    db.commit()

    def fake(url: str, **kwargs):
        # The owner deletes part 2 in the web app, mid-download.
        db.query(PostSegment).filter(PostSegment.post_id == post.id).delete()
        db.commit()
        return Fetched(data=_encoded("PNG"), mime="image/png", ext="png",
                       width=8, height=8)

    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", fake)

    with pytest.raises(ToolError) as raised:
        await attach_media_from_url(post_id=str(post.id), url=IMAGE_URL, part=2)
    assert _error(raised)["code"] == "part_out_of_range"
    # Nothing was claimed and nothing was stored.
    assert _rows(db, post) == []
    assert store["objects"] == {}
