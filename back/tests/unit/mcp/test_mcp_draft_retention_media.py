"""A file the retention sweep removed is no attachment on the agent surfaces.

The sweep keeps the ``post_media`` row as ``status="removed"`` with
``public_url=''`` so the web app can say why the file is gone; ``get_post_media``
and the list's batch load return it for that. ``list_drafts`` and
``get_draft`` (MCP and ``/api/v1``, one set of operations) count and list
uploaded files only, while the web read keeps the removed row.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.post import Post
from tests.factories import make_post_media, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db


@pytest.fixture()
def solo(db, monkeypatch):
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, connection


def _post(db, draft) -> Post:
    db.expire_all()
    return db.query(Post).filter(Post.id == uuid.UUID(draft["id"])).one()


def _removed(db, post, user):
    return make_post_media(
        db, post, user_id=user.id, status="removed", public_url="",
        removed_reason="retention",
    )


async def test_a_retention_removed_file_is_not_an_attachment(db, fake_redis, solo):
    from app.mcp.tools_drafts import create_draft, get_draft, list_drafts
    from app.services.media import get_post_media

    user, _connection = solo
    gone = (await create_draft(parts=[{"text": "gone"}]))["draft"]
    live = (await create_draft(parts=[{"text": "live"}]))["draft"]
    removed = _removed(db, _post(db, gone), user)
    kept = make_post_media(db, _post(db, live), user_id=user.id)

    items = {item["id"]: item for item in (await list_drafts())["items"]}
    assert "media_count" not in items[gone["id"]]
    assert items[live["id"]]["media_count"] == 1

    part = (await get_draft(post_id=gone["id"]))["draft"]["parts"][0]
    assert part["media"] == [] and part["media_ids"] == []
    live_part = (await get_draft(post_id=live["id"]))["draft"]["parts"][0]
    assert live_part["media_ids"] == [str(kept.id)]

    # The web's read is unchanged: the row stays for its retention note.
    assert [m.id for m in get_post_media(db, uuid.UUID(gone["id"]))] == [removed.id]


async def test_the_web_list_still_carries_the_removed_row(db, fake_redis, solo):
    from app.schemas.post import PostListFilters
    from app.services import posts as posts_service

    user, _connection = solo
    from app.mcp.tools_drafts import create_draft

    gone = (await create_draft(parts=[{"text": "gone"}]))["draft"]
    removed = _removed(db, _post(db, gone), user)

    page = posts_service.list_posts(db, user, PostListFilters(limit=10))
    rows = page.media_by_post.get(uuid.UUID(gone["id"])) or []
    assert [(m.id, m.removed_reason) for m in rows] == [(removed.id, "retention")]


@pytest.fixture()
def r2_deletes(monkeypatch):
    """Storage deletes recorded, never sent (no R2 credentials in tests)."""
    deleted: list[str] = []
    monkeypatch.setattr("app.services.r2_storage.delete_objects", deleted.extend)
    monkeypatch.setattr("app.services.media.delete_object", deleted.append)
    return deleted


def _thread_with_removed_row(db, draft, user):
    """Part 2 holds one live file and one retention-removed row."""
    post = _post(db, draft)
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    live = make_post_media(db, post, segment_id=segment.id, user_id=user.id, position=0)
    removed = make_post_media(
        db, post, segment_id=segment.id, user_id=user.id, position=1,
        status="removed", public_url="", removed_reason="retention",
    )
    db.flush()
    return segment.id, live.id, removed.id


def _segment_of(db, media_id):
    from app.models.post_media import PostMedia

    db.expire_all()
    row = db.query(PostMedia).filter(PostMedia.id == media_id).one_or_none()
    return "gone" if row is None else row.segment_id


async def test_the_round_trip_leaves_a_removed_row_on_its_part(
    db, fake_redis, solo, r2_deletes
):
    """``get_draft`` does not list the removed row, so ``update_draft`` sending
    back what it read must not count it as detached: it stays on part 2 for the
    web's retention note, and nothing lands on part 1."""
    from app.mcp.tools_drafts import create_draft, get_draft, update_draft

    user, _connection = solo
    draft = (await create_draft(parts=[{"text": "one"}, {"text": "two"}]))["draft"]
    segment_id, live_id, removed_id = _thread_with_removed_row(db, draft, user)

    read = (await get_draft(post_id=draft["id"]))["draft"]
    assert read["parts"][1]["media_ids"] == [str(live_id)]

    edited = (
        await update_draft(
            post_id=draft["id"],
            parts=[
                {"id": p["id"], "text": p["text"] + "!", "media_ids": p["media_ids"]}
                for p in read["parts"]
            ],
        )
    )["draft"]

    assert [p["media_ids"] for p in edited["parts"]] == [[], [str(live_id)]]
    assert _segment_of(db, removed_id) == segment_id
    assert _segment_of(db, live_id) == segment_id
    assert r2_deletes == []


async def test_a_detached_live_file_still_goes_to_part_one(
    db, fake_redis, solo, r2_deletes
):
    """``media_ids: []`` on part 2 detaches its live file to part 1, as before;
    the removed row is no attachment to detach and stays on part 2."""
    from app.mcp.tools_drafts import create_draft, update_draft

    user, _connection = solo
    draft = (await create_draft(parts=[{"text": "one"}, {"text": "two"}]))["draft"]
    segment_id, live_id, removed_id = _thread_with_removed_row(db, draft, user)

    cleared = (
        await update_draft(
            post_id=draft["id"],
            parts=[
                {"text": "one"},
                {"id": draft["parts"][1]["id"], "text": "two", "media_ids": []},
            ],
        )
    )["draft"]

    assert [p["media_ids"] for p in cleared["parts"]] == [[str(live_id)], []]
    assert _segment_of(db, live_id) is None
    assert _segment_of(db, removed_id) == segment_id
    assert r2_deletes == []


async def test_remove_media_still_deletes_the_live_file(
    db, fake_redis, solo, r2_deletes
):
    from app.mcp.tools_drafts import create_draft
    from app.mcp.tools_media import remove_media

    user, _connection = solo
    draft = (await create_draft(parts=[{"text": "one"}, {"text": "two"}]))["draft"]
    segment_id, live_id, removed_id = _thread_with_removed_row(db, draft, user)

    body = await remove_media(post_id=draft["id"], media_id=str(live_id))

    assert body["removed"] == {"id": str(live_id)}
    assert _segment_of(db, live_id) == "gone"
    assert _segment_of(db, removed_id) == segment_id
    assert len(r2_deletes) == 1
