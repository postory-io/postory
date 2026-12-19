"""``services.studio_drafts.save_session_post`` — the one Studio save path (.1).

Real DB (the ``db`` fixture rolls every row back): the function's whole point is
what lands in ``posts`` / ``post_segments`` / ``post_media`` through
``services.posts.create_post``, so a mocked session would prove nothing. The
two callers (the agent tool and ``POST /api/posts/from-session``) have their own
tests; these pin the shared behaviour: one post, a thread, per-account versions
and settings, the extra accounts, shadow media and the ``post_created`` event.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.config import settings
from app.models.post import Post
from app.models.post_media import PostMedia
from app.services.post_variants import draft_target_ids
from app.services.studio_drafts import save_session_post
from tests.factories import (
    make_linkedin_connection,
    make_post_media,
    make_thread_post,
    make_threads_connection,
    make_x_connection,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)


@pytest.fixture()
def events(monkeypatch):
    """Every ``post_created`` capture, in order."""
    seen: list[dict] = []
    import app.services.posts.created_event as created_event

    monkeypatch.setattr(
        created_event, "analytics_capture",
        lambda **kw: seen.append(kw),
    )
    return seen


def _session_post(**kw) -> dict:
    return {"id": str(uuid.uuid4()), "post": "hello world", "parts": None, "model": None, **kw}


def _drafts(db, user) -> list[Post]:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").all()


def test_single_post_keeps_every_studio_field(db, user, x_connection, events):
    session_post = _session_post(
        post="drafted in Studio",
        model="grok-4-5",
        social_connection_id=str(x_connection.id),
        community_id="12345",
        share_with_followers=False,
    )

    saved = save_session_post(db, user, {"_session_id": "s-1"}, session_post)

    (draft,) = _drafts(db, user)
    assert saved.post.id == draft.id and saved.connection.id == x_connection.id
    assert draft.content == "drafted in Studio"
    assert draft.is_thread is False and draft.segments == []
    assert draft.model == "grok"  # the family slug the FE filters on
    assert draft.social_connection_id == x_connection.id
    assert draft.community_id == "12345" and draft.share_with_followers is False
    # Provenance as Studio wrote it before the one save path.
    assert draft.created_via == "chat" and draft.mcp_grant_id is None
    assert draft.event_date is not None  # on the calendar, like every draft
    (event,) = events
    assert event["event"] == "post_created"
    assert event["properties"]["source"] == "chat"
    assert event["properties"]["session_id"] == "s-1"
    assert "created_via" not in event["properties"]


def test_session_account_is_the_fallback_and_a_foreign_one_is_dropped(
    db, user, second_user, x_connection, events
):
    save_session_post(db, user, {"social_connection_id": str(x_connection.id)}, _session_post())
    foreign = make_x_connection(db, second_user)
    save_session_post(db, user, {}, _session_post(post="probe", social_connection_id=str(foreign.id)))
    save_session_post(db, user, {"social_connection_id": "not-a-uuid"}, _session_post(post="loose"))

    by_text = {d.content: d for d in _drafts(db, user)}
    assert by_text["hello world"].social_connection_id == x_connection.id
    # Ownership-scoped (create_post.load_connection): never another tenant's account.
    assert by_text["probe"].social_connection_id is None
    assert by_text["loose"].social_connection_id is None
    assert db.query(Post).filter(Post.user_id == second_user.id).count() == 0


def test_thread_saves_one_post_with_its_parts_in_order(db, user, threads_connection, events):
    session_post = _session_post(
        post="one", parts=["one", "two", "  ", "three"],
        social_connection_id=str(threads_connection.id),
        topic_tag="launch", is_ghost=True,
    )

    save_session_post(db, user, {}, session_post)

    (draft,) = _drafts(db, user)
    assert draft.is_thread is True
    assert draft.content == "one"
    assert [s.content for s in sorted(draft.segments, key=lambda s: s.position)] == ["two", "three"]
    assert draft.topic_tag == "launch" and draft.is_ghost is True


def test_thread_on_an_account_that_cannot_thread_is_refused(db, user):
    linkedin = make_linkedin_connection(db, user)
    with pytest.raises(HTTPException) as exc:
        save_session_post(
            db, user, {}, _session_post(parts=["a", "b"], social_connection_id=str(linkedin.id)),
        )
    assert exc.value.status_code == 400
    assert _drafts(db, user) == []


def test_per_account_versions_settings_and_targets_carry_over(db, user, x_connection, events):
    threads = make_threads_connection(db, user)
    second_x = make_x_connection(db, user)
    session_post = _session_post(
        post="shared", parts=["shared", "tail"],
        social_connection_id=str(x_connection.id),
        per_connection_settings={
            str(x_connection.id): {"community_id": "c1", "share_with_followers": True},
            str(threads.id): {
                "target": True,
                "parts_override": ["threads one", "threads two", "threads three"],
                "topic_tag": "tea", "is_ghost": True,
                # Not a Threads setting: dropped like a composer save drops it.
                "community_id": "x-only",
            },
            str(second_x.id): {"target": True},
            "not-a-uuid": {"target": True},
        },
    )

    save_session_post(db, user, {}, session_post)

    (draft,) = _drafts(db, user)
    stored = draft.per_connection_settings
    assert stored[str(threads.id)] == {
        "target": True,
        "parts_override": ["threads one", "threads two", "threads three"],
        "topic_tag": "tea", "is_ghost": True,
    }
    assert stored[str(second_x.id)] == {"target": True}
    assert stored[str(x_connection.id)]["community_id"] == "c1"
    assert "target" not in stored[str(x_connection.id)]  # the primary carries no mark
    assert "not-a-uuid" not in stored
    assert draft.community_id == "c1"
    assert set(draft_target_ids(draft)) == {str(x_connection.id), str(threads.id), str(second_x.id)}


def test_single_post_text_version_is_kept_and_a_canonical_copy_is_not(db, user, x_connection, events):
    threads = make_threads_connection(db, user)
    other = make_threads_connection(db, user)
    session_post = _session_post(
        post="shared",
        social_connection_id=str(x_connection.id),
        per_connection_settings={
            str(threads.id): {"target": True, "content_override": "threads text"},
            str(other.id): {"target": True, "content_override": "shared"},
        },
    )

    save_session_post(db, user, {}, session_post)

    (draft,) = _drafts(db, user)
    assert draft.per_connection_settings[str(threads.id)]["content_override"] == "threads text"
    assert "content_override" not in draft.per_connection_settings[str(other.id)]


def test_a_version_keyed_by_another_users_account_is_refused(db, user, second_user, x_connection):
    foreign = make_x_connection(db, second_user)
    session_post = _session_post(
        social_connection_id=str(x_connection.id),
        per_connection_settings={str(foreign.id): {"content_override": "probe"}},
    )
    with pytest.raises(HTTPException) as exc:
        save_session_post(db, user, {}, session_post)
    assert exc.value.status_code == 400


def test_thread_media_follows_each_part_from_the_users_own_shadow(
    db, r2, user, threads_connection, events  # noqa: F811
):
    shadow = make_thread_post(db, user, parts=("one", "two"), status="session_shadow")
    seg = shadow.segments[0]
    lead = make_post_media(db, shadow, position=0)
    part_two = make_post_media(db, shadow, position=0, segment_id=seg.id)
    db.commit()
    for media in (lead, part_two):
        r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"bytes")

    saved = save_session_post(
        db, user, {},
        _session_post(post="one", parts=["one", "two"], db_post_id=str(shadow.id),
                      social_connection_id=str(threads_connection.id)),
    )

    assert saved.media_count == 2
    (draft,) = _drafts(db, user)
    rows = db.query(PostMedia).filter(PostMedia.post_id == draft.id).all()
    (draft_seg,) = draft.segments
    assert sorted(str(m.segment_id) for m in rows) == sorted(["None", str(draft_seg.id)])
    assert events[0]["properties"]["media_count"] == 2


def test_another_users_shadow_gives_no_media(db, r2, user, second_user, events):  # noqa: F811
    peer = make_thread_post(db, second_user, parts=("x",), status="session_shadow")
    media = make_post_media(db, peer)
    db.commit()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"peer")

    saved = save_session_post(db, user, {}, _session_post(db_post_id=str(peer.id)))

    assert saved.media_count == 0
    (draft,) = _drafts(db, user)
    assert db.query(PostMedia).filter(PostMedia.post_id == draft.id).count() == 0


def test_mcp_caller_is_recorded_as_mcp(db, user, events):
    """The MCP Studio tool (E8) saves through here too; its provenance says so."""
    saved = save_session_post(db, user, {}, _session_post(), created_via="mcp")
    assert saved.post.created_via == "mcp"
    assert events[0]["properties"]["created_via"] == "mcp"


def test_a_media_copy_failure_after_the_commit_still_fires_post_created(db, user, events, monkeypatch):
    """The draft is committed before the shadow's media copy; a copy
    that raises must not leave it without its event (a retry of the same key
    replays it and would fire nothing)."""
    import app.services.studio_drafts as studio_drafts

    def _boom(*_a, **_kw):
        raise RuntimeError("r2 down")

    monkeypatch.setattr(studio_drafts, "_copy_shadow_media", _boom)
    key = uuid.uuid4()
    with pytest.raises(RuntimeError):
        save_session_post(db, user, {}, _session_post(), idempotency_key=key)

    (draft,) = _drafts(db, user)
    assert [e["properties"]["post_id"] for e in events] == [draft.id]
    assert events[0]["properties"]["media_count"] == 0
    replay = save_session_post(db, user, {}, _session_post(), idempotency_key=key)
    assert replay.replayed and len(events) == 1
