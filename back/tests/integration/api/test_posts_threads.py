"""Threads over the posts API: create/update/read, and per-part media assignment.

The wire shape is asymmetric on purpose — a request sends `parts: [{id?, content, media_ids}]`
while the response returns part 1 on `content`/`media` and parts 2..N as `segments`. Round
tripping that is where the bugs live: `_apply_thread_parts` has to *upsert* segments (a part
re-sent with its id keeps its row, and therefore its media), delete the segments that vanished
along with their media rows AND their R2 objects, and re-home media between parts without the
`delete-orphan` cascade eating a row that merely moved. GET has to hydrate all of it back, or
the thread editor loses media the moment it is reopened.
"""

import uuid as _uuid
from types import SimpleNamespace

import pytest

from app.api.routes.posts import _apply_thread_parts
from app.models.post_media import PostMedia
from app.schemas.post import PartInput
from app.services.threads_util import get_thread_parts_media
from tests.factories import (
    make_linkedin_connection,
    make_post,
    make_post_media,
    make_threads_connection,
    make_x_connection,
)


# ─── Posts API (HTTP) ────────────────────────────────────────────────────────


def test_api_create_thread(client, user_token):
    resp = client.post(
        "/api/posts",
        json={
            "content": "hook",
            "parts": [
                {"content": "hook"},
                {"content": "second"},
                {"content": "third"},
            ],
        },
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["is_thread"] is True
    assert body["content"] == "hook"
    assert [s["content"] for s in body["segments"]] == ["second", "third"]
    # Each segment exposes an id + (empty) media list.
    assert all("id" in s and s["media"] == [] for s in body["segments"])


def test_api_create_single_post_backward_compat(client, user_token):
    resp = client.post(
        "/api/posts",
        json={"content": "just one"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["is_thread"] is False
    assert body["segments"] == []


def test_api_saves_platform_settings_for_every_multi_publish_account(
    client, user_token, test_user, db
):
    threads = make_threads_connection(db, test_user, platform_username="threads-user")
    x = make_x_connection(db, test_user, platform_username="x-user")

    resp = client.post(
        "/api/posts",
        json={
            "content": "shared",
            "social_connection_id": str(threads.id),
            "connection_platform_settings": {
                str(threads.id): {
                    "topic_tag": "AI",
                    "community_id": "must-not-leak",
                    "is_ghost": False,
                },
                str(x.id): {
                    "topic_tag": "must-not-leak",
                    "community_id": "123",
                    "share_with_followers": False,
                    "is_ghost": True,
                },
            },
        },
        headers={"Authorization": f"Bearer {user_token}"},
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["per_connection_settings"][str(threads.id)] == {
        "topic_tag": "AI",
        "is_ghost": False,
    }
    assert body["per_connection_settings"][str(x.id)] == {
        "community_id": "123",
        "share_with_followers": False,
    }
    assert body["topic_tag"] == "AI"
    assert body["community_id"] is None


def test_api_update_thread_replace_all(client, user_token):
    created = client.post(
        "/api/posts",
        json={"content": "a", "parts": [{"content": "a"}, {"content": "b"}, {"content": "c"}]},
        headers={"Authorization": f"Bearer {user_token}"},
    ).json()
    pid = created["id"]
    # Capture the id of segment "b" so we can verify upsert keeps it stable.
    seg_b_id = next(s["id"] for s in created["segments"] if s["content"] == "b")

    # Shrink the thread to 2 parts, keeping segment "b" (sent with its id, edited).
    resp = client.put(
        f"/api/posts/{pid}",
        json={"parts": [{"content": "a"}, {"id": seg_b_id, "content": "b2"}]},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 200, resp.text
    segs = resp.json()["segments"]
    assert [s["content"] for s in segs] == ["b2"]
    assert segs[0]["id"] == seg_b_id  # upsert kept the same segment row

    # Collapse to a single post.
    resp = client.put(
        f"/api/posts/{pid}",
        json={"parts": [{"content": "only"}]},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_thread"] is False
    assert body["segments"] == []
    assert body["content"] == "only"


# ─── Per-part media assignment (_apply_thread_parts) ─────────────────────────


@pytest.fixture()
def media_thread(db, test_user):
    """A draft Post with 4 uploaded PostMedia rows (all initially part-1)."""
    post = make_post(db, test_user, content="p1", status="draft")
    media = [
        make_post_media(db, post, r2_key=f"k{i}", public_url=f"u{i}", position=i)
        for i in range(4)
    ]
    return SimpleNamespace(post=post, media=media)


def test_apply_parts_assigns_media_to_segments(db, media_thread, test_user):
    m = media_thread.media
    # Force-load the filtered, delete-orphan Post.media collection BEFORE moving
    # media onto segments — guards against a spurious orphan-delete when a media
    # row leaves the (segment_id IS NULL) collection.
    assert len(list(media_thread.post.media)) == 4
    parts = [
        PartInput(content="p1", media_ids=[m[0].id]),
        PartInput(content="p2", media_ids=[m[1].id, m[2].id]),
        PartInput(content="p3", media_ids=[m[3].id]),
    ]
    _apply_thread_parts(db, media_thread.post, parts, test_user.id)
    db.commit()
    db.expire_all()

    post = media_thread.post
    segs = sorted(post.segments, key=lambda s: s.position)
    assert len(segs) == 2
    # part 1 media: segment_id NULL
    m0 = db.query(PostMedia).filter(PostMedia.id == m[0].id).first()
    assert m0.segment_id is None and m0.position == 0
    # part 2 media: both point at segment 1, ordered
    m1 = db.query(PostMedia).filter(PostMedia.id == m[1].id).first()
    m2 = db.query(PostMedia).filter(PostMedia.id == m[2].id).first()
    assert m1.segment_id == segs[0].id and m2.segment_id == segs[0].id
    assert {m1.position, m2.position} == {0, 1}
    # part 3 media -> segment 2
    m3 = db.query(PostMedia).filter(PostMedia.id == m[3].id).first()
    assert m3.segment_id == segs[1].id


def test_apply_parts_upsert_preserves_media_on_edit(db, media_thread, test_user):
    """Editing a part's text (same segment id) keeps its media attached."""
    m = media_thread.media
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id]),
        PartInput(content="p2", media_ids=[m[1].id]),
    ], test_user.id)
    db.commit()
    db.expire_all()
    seg_id = media_thread.post.segments[0].id

    # Re-save with the SAME segment id but edited text — media must stay.
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id]),
        PartInput(id=seg_id, content="p2 edited", media_ids=[m[1].id]),
    ], test_user.id)
    db.commit()
    db.expire_all()

    segs = media_thread.post.segments
    assert len(segs) == 1 and segs[0].id == seg_id and segs[0].content == "p2 edited"
    m1 = db.query(PostMedia).filter(PostMedia.id == m[1].id).first()
    assert m1.segment_id == seg_id


def test_apply_parts_vanished_segment_deletes_its_media(
    db, media_thread, test_user, monkeypatch
):
    """Dropping a part removes its segment AND cascades its media.

    The R2 half is the next test's; patched here because this stack has no R2
    credentials and the orphan cleanup (on commit) would raise before the DB
    assertions wherever the credentials are absent.
    """
    import app.services.r2_storage as r2

    monkeypatch.setattr(r2, "delete_objects", lambda keys: list(keys))

    m = media_thread.media
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id]),
        PartInput(content="p2", media_ids=[m[1].id]),
    ], test_user.id)
    db.commit()
    db.expire_all()

    # Collapse to a single post — segment (and its media m[1]) must be gone.
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id]),
    ], test_user.id)
    db.commit()
    db.expire_all()

    assert media_thread.post.segments == []
    assert db.query(PostMedia).filter(PostMedia.id == m[1].id).first() is None
    assert db.query(PostMedia).filter(PostMedia.id == m[0].id).first() is not None


def test_apply_parts_vanished_segment_deletes_r2_objects(db, media_thread, test_user, monkeypatch):
    """Dropping a part with media must delete its R2 objects, not just DB rows."""
    import app.services.r2_storage as r2

    deleted_keys: list[str] = []
    monkeypatch.setattr(r2, "delete_objects", lambda keys: deleted_keys.extend(keys))

    m = media_thread.media  # m[1].r2_key == "k1"
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id]),
        PartInput(content="p2", media_ids=[m[1].id]),
    ], test_user.id)
    db.commit()
    db.expire_all()

    # Drop part 2 — its media's R2 key must be scheduled for deletion.
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id]),
    ], test_user.id)
    db.commit()

    assert "k1" in deleted_keys
    assert "k0" not in deleted_keys
    assert db.query(PostMedia).filter(PostMedia.id == m[1].id).first() is None


def test_get_thread_parts_media_groups_correctly(db, media_thread, test_user):
    m = media_thread.media
    # Assign all 4 media so none are left dangling as part-1 by default.
    _apply_thread_parts(db, media_thread.post, [
        PartInput(content="p1", media_ids=[m[0].id, m[3].id]),
        PartInput(content="p2", media_ids=[m[1].id, m[2].id]),
    ], test_user.id)
    db.commit()
    db.expire_all()

    parts = get_thread_parts_media(db, media_thread.post)
    assert [text for text, _ in parts] == ["p1", "p2"]
    assert parts[0][1] == [m[0].id, m[3].id]
    assert parts[1][1] == [m[1].id, m[2].id]


def test_api_thread_on_linkedin_rejected(client, user_token, test_user, db):
    conn = make_linkedin_connection(db, test_user, platform_username="li")

    resp = client.post(
        "/api/posts",
        json={
            "content": "a",
            "parts": [{"content": "a"}, {"content": "b"}],
            "social_connection_id": str(conn.id),
        },
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "LinkedIn does not support multipart posts"


# ─── GET /posts/{id} hydration (per-part media) ──────────────────────────────


def test_api_get_post_returns_part_media(client, user_token, db, test_user):
    """Regression: the thread editor hydrates from GET /posts/{id}; it must return
    each part's media (the route was missing, so getPost 404'd and media vanished
    on reopen)."""
    created = client.post(
        "/api/posts",
        json={"content": "a", "parts": [{"content": "a"}, {"content": "b"}]},
        headers={"Authorization": f"Bearer {user_token}"},
    ).json()
    pid = created["id"]
    seg_id = created["segments"][0]["id"]

    # A video attached to part 2 (segment "b").
    db.add(PostMedia(
        id=_uuid.uuid4(), post_id=_uuid.UUID(pid), segment_id=_uuid.UUID(seg_id),
        user_id=test_user.id, r2_key="vk", public_url="vu", media_type="video",
        mime_type="video/mp4", file_size=10, file_name="v.mp4", status="uploaded", position=0,
    ))
    db.flush()

    resp = client.get(f"/api/posts/{pid}", headers={"Authorization": f"Bearer {user_token}"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_thread"] is True
    assert [s["content"] for s in body["segments"]] == ["b"]
    assert [md["media_type"] for md in body["segments"][0]["media"]] == ["video"]
    assert body["media"] == []  # part 1 carries none


def test_api_get_post_not_found(client, user_token):
    resp = client.get(
        f"/api/posts/{_uuid.uuid4()}",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 404
