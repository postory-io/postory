"""`/{id}/posts/{pid}` — edit, archive, restore, purge.

Invariant 5 of the domain: **session state and the
shadow `Post` row must be content-identical after any successful mutation**. The
shadow is what the scheduler and the publisher read, so a route that updates one
and not the other publishes stale text with no visible symptom until it is live.

Every test that lets route code call `db.rollback()` commits its arrangement
first: the `db` fixture runs on a savepoint, so an application rollback discards
everything flushed since the last commit — including the fixtures.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.post import Post
from app.models.post_media import PostMedia
from tests.factories import (
    make_bluesky_connection,
    make_linkedin_connection,
    make_post,
    make_post_media,
    make_post_segment,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from app.services.task_redis import try_acquire_user_task

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _customize_turns_run_inline(monkeypatch):
    """Customize post queues its turn and waits for it: the turn runs here."""
    from tests.support.turns import turns_run_inline

    turns_run_inline(monkeypatch)


def _shadow(db, user, content="old text", **kw):
    """A `session_shadow` Post — the publishable twin of a session post."""
    post = make_post(db, user, content=content, status="session_shadow", **kw)
    db.flush()
    return post


def _seed(fake_adk, user, post, **state):
    base = make_session_state(posts=[post], selected_post_id=post["id"])
    base.update(state)
    return fake_adk.seed(user.id, state=base)


# --------------------------------------------------------------------------- #
# PUT /{session_id}/posts/{post_id}
# --------------------------------------------------------------------------- #
def test_update_post_mirrors_content_onto_the_shadow_and_archives_the_old_copy(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Two things must happen on every edit: the shadow catches up (it is what
    gets published) and the previous version is kept (the FE's undo/history)."""
    shadow = _shadow(db, user, content="old text")
    post = make_session_post(post="old text", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}", json={"post": "new text"}, headers=as_user
    )
    assert resp.status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"][0]["post"] == "new text"
    assert [a["post"] for a in state["archived_posts"]] == ["old text"]
    assert state["archived_posts"][0]["original_post_id"] == post["id"]

    db.refresh(shadow)
    assert shadow.content == "new text"


def test_settings_only_save_updates_post_and_shadow_but_adds_no_history_copy(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Scheduling resends the unchanged text with a new date, account and
    per-account settings: the live post and its shadow change, History does not —
    a copy identical to the live post would only Restore into a duplicate."""
    conn_a = make_x_connection(db, user)
    conn_b = make_x_connection(db, user)
    shadow = _shadow(db, user, content="same text", social_connection_id=conn_a.id)
    post = make_session_post(post="same text", db_post_id=str(shadow.id), social_connection_id=str(conn_a.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={
            "post": "same text",
            "social_connection_id": str(conn_b.id),
            "event_date": "2026-11-05T09:00:00Z",
            "share_with_followers": False,
            "connection_platform_settings": {str(conn_b.id): {"community_id": "community-7"}},
        },
        headers=as_user,
    )
    assert resp.status_code == 200, resp.text

    state = fake_adk.raw_state(user.id, sid)
    assert state["archived_posts"] == []
    saved = state["posts"][0]
    assert saved["post"] == "same text"
    assert saved["social_connection_id"] == str(conn_b.id)
    assert saved["event_date"] == "2026-11-05T09:00:00+00:00"
    assert saved["per_connection_settings"][str(conn_b.id)]["community_id"] == "community-7"
    db.refresh(shadow)
    assert shadow.social_connection_id == conn_b.id
    assert shadow.event_date.isoformat() == "2026-11-05T09:00:00+00:00"
    assert shadow.share_with_followers is False


def test_account_version_text_edit_archives_and_restore_returns_the_old_text(
    client, db, fake_adk, user, as_user, fake_redis
):
    """A single-account post's inline edit is saved as that account's own
    text version (per_connection_settings), not the main text. It is still text
    the user sees: one History entry, and Restore brings back the previous text.
    Resending the same version with only a setting changed adds no entry."""
    conn = make_x_connection(db, user)
    cid = str(conn.id)
    shadow = _shadow(db, user, content="main text", social_connection_id=conn.id,
                     per_connection_settings={cid: {"content_override": "account v1"}})
    db.commit()
    post = make_session_post(post="main text", db_post_id=str(shadow.id), social_connection_id=cid,
                             per_connection_settings={cid: {"content_override": "account v1"}})
    sid = _seed(fake_adk, user, post)
    url = f"/api/sessions/{sid}/posts/{post['id']}"

    same = client.put(url, json={
        "post": "main text",
        "connection_content_overrides": {cid: "account v1"},
        "connection_platform_settings": {cid: {"community_id": "community-7"}},
    }, headers=as_user)
    assert same.status_code == 200, same.text
    assert fake_adk.raw_state(user.id, sid)["archived_posts"] == []

    edited = client.put(url, json={
        "post": "main text", "connection_content_overrides": {cid: "account v2"},
    }, headers=as_user)
    assert edited.status_code == 200, edited.text
    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"][0]["post"] == "main text"
    assert state["posts"][0]["per_connection_settings"][cid]["content_override"] == "account v2"
    archived = state["archived_posts"]
    assert len(archived) == 1
    assert archived[0]["per_connection_settings"][cid]["content_override"] == "account v1"

    restored = client.post(f"/api/sessions/{sid}/posts/{archived[0]['id']}/restore", headers=as_user)
    assert restored.status_code == 200, restored.text
    state = fake_adk.raw_state(user.id, sid)
    back = next(p for p in state["posts"] if p["id"] == archived[0]["id"])
    assert back["per_connection_settings"][cid]["content_override"] == "account v1"


def test_account_parts_version_edit_archives(
    client, db, fake_adk, user, as_user, fake_redis
):
    """An account's own thread version is text too: changing one of its
    parts archives the old version."""
    conn = make_x_connection(db, user)
    cid = str(conn.id)
    shadow = _shadow(db, user, content="one", social_connection_id=conn.id)
    db.commit()
    post = make_session_post(post="one", db_post_id=str(shadow.id), social_connection_id=cid)
    sid = _seed(fake_adk, user, post)

    resp = client.put(f"/api/sessions/{sid}/posts/{post['id']}", json={
        "connection_parts_overrides": {cid: [{"content": "first"}, {"content": "second"}]},
    }, headers=as_user)
    assert resp.status_code == 200, resp.text
    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"][0]["per_connection_settings"][cid]["parts_override"] == ["first", "second"]
    assert len(state["archived_posts"]) == 1
    assert cid not in (state["archived_posts"][0]["per_connection_settings"] or {})


def test_thread_save_archives_only_when_text_or_part_media_changed(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Resending a thread's parts and media unchanged adds no History copy;
    moving one image to another part is a content change and archives as before."""
    shadow = _shadow(db, user, content="one", is_thread=True)
    seg = make_post_segment(db, shadow, content="two", position=1)
    # Uploads number positions per post; a save renumbers per part. Neither is a change.
    m1 = make_post_media(db, shadow, position=3)
    m2 = make_post_media(db, shadow, position=5, segment_id=seg.id)
    db.commit()
    post = make_session_post(post="one", parts=["one", "two"], is_thread=True, db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)
    url = f"/api/sessions/{sid}/posts/{post['id']}"

    def parts(part1_media, part2_media):
        return [
            {"content": "one", "media_ids": [str(m.id) for m in part1_media]},
            {"id": str(seg.id), "content": "two", "media_ids": [str(m.id) for m in part2_media]},
        ]

    same = client.put(url, json={"post": "one", "parts": parts([m1], [m2]),
                                 "event_date": "2026-11-05T09:00:00Z"}, headers=as_user)
    assert same.status_code == 200, same.text
    assert fake_adk.raw_state(user.id, sid)["archived_posts"] == []

    moved = client.put(url, json={"post": "one", "parts": parts([], [m1, m2])}, headers=as_user)
    assert moved.status_code == 200, moved.text
    archived = fake_adk.raw_state(user.id, sid)["archived_posts"]
    assert [(a["post"], a["parts"]) for a in archived] == [("one", ["one", "two"])]
    db.refresh(m1)
    assert m1.segment_id == seg.id


def test_running_agent_refuses_edit_before_shadow_or_session_write(
    client, db, fake_adk, user, as_user, fake_redis,
):
    shadow = _shadow(db, user, content="original")
    post = make_session_post(post="original", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)
    assert try_acquire_user_task(str(user.id), sid, "active-run")

    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"post": "must not save"}, headers=as_user,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Generation in progress. Try again when it finishes."
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "original"
    db.refresh(shadow)
    assert shadow.content == "original"
    assert fake_redis.llen(f"adk:session:deltas:{sid}") == 0


def test_running_agent_refuses_archive_restore_and_history_delete(
    client, db, fake_adk, user, as_user, fake_redis,
):
    from app.services.task_redis import try_acquire_user_task

    active = make_session_post(post="active")
    archived = make_session_post(post="archived")
    archived["archived_at"] = "2026-10-24T00:00:00+00:00"
    sid = fake_adk.seed(user.id, state=make_session_state(
        posts=[active], archived_posts=[archived], selected_post_id=active["id"],
    ))
    assert try_acquire_user_task(str(user.id), sid, "active-run")
    before = fake_adk.raw_state(user.id, sid)

    urls = [
        ("delete", f"/api/sessions/{sid}/posts/{active['id']}"),
        ("delete", f"/api/sessions/{sid}/posts/{active['id']}?hard=true"),
        ("post", f"/api/sessions/{sid}/posts/{archived['id']}/restore"),
        ("delete", f"/api/sessions/{sid}/posts/{archived['id']}/archived"),
    ]
    for method, url in urls:
        response = getattr(client, method)(url, headers=as_user)
        assert response.status_code == 409, (url, response.text)
        assert fake_adk.raw_state(user.id, sid) == before


def test_running_agent_refuses_shadow_creation_and_studio_shadow_update(
    client, db, fake_adk, user, as_user, fake_redis,
):
    from app.services.task_redis import try_acquire_user_task

    shadow = _shadow(db, user, content="unchanged")
    with_shadow = make_session_post(post="unchanged", db_post_id=str(shadow.id))
    without_shadow = make_session_post(post="needs media")
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[with_shadow, without_shadow]))
    count_before = db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count()
    assert try_acquire_user_task(str(user.id), sid, "active-run")

    create = client.post(
        "/api/posts/session-shadow",
        json={"session_id": sid, "session_post_id": without_shadow["id"]}, headers=as_user,
    )
    update = client.put(
        f"/api/posts/{shadow.id}?session_id={sid}",
        json={"content": "must not save"}, headers=as_user,
    )

    assert create.status_code == update.status_code == 409
    assert db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count() == count_before
    db.refresh(shadow)
    assert shadow.content == "unchanged"


def test_shadow_creation_rolls_back_committed_row_when_state_write_loses_lease(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from fastapi import HTTPException

    post = make_session_post(post="draft without media")
    sid = _seed(fake_adk, user, post)
    before = db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count()

    async def lost_state_write(**_kwargs):
        raise HTTPException(status_code=503, detail="Lease lost")

    monkeypatch.setattr("app.services.sessions.post_shadow_create.update_session_state", lost_state_write)
    response = client.post(
        "/api/posts/session-shadow",
        json={"session_id": sid, "session_post_id": post["id"]}, headers=as_user,
    )

    assert response.status_code == 503
    assert db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count() == before
    assert fake_adk.raw_state(user.id, sid)["posts"][0].get("db_post_id") is None


def test_shadow_creation_keeps_landed_link_after_lost_adk_reply_and_repairs_stale_id(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services.sessions import post_shadow_create as posts_session

    post = make_session_post(post="needs media")
    sid = _seed(fake_adk, user, post)
    real_write = posts_session.update_session_state

    async def landed_then_raise(**kwargs):
        await real_write(**kwargs)
        raise RuntimeError("ADK reply lost")

    monkeypatch.setattr(posts_session, "update_session_state", landed_then_raise)
    url = "/api/posts/session-shadow"
    body = {"session_id": sid, "session_post_id": post["id"]}
    response = client.post(url, json=body, headers=as_user)

    assert response.status_code == 201
    first_id = uuid.UUID(response.json()["db_post_id"])
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["db_post_id"] == str(first_id)
    assert db.query(Post).filter(Post.id == first_id).count() == 1

    monkeypatch.setattr(posts_session, "update_session_state", real_write)
    db.query(Post).filter(Post.id == first_id).delete()
    db.commit()
    repaired = client.post(url, json=body, headers=as_user)
    assert repaired.status_code == 201
    assert repaired.json()["db_post_id"] != str(first_id)
    assert db.query(Post).filter(Post.id == uuid.UUID(repaired.json()["db_post_id"])).count() == 1


def test_shadow_scalar_edit_restores_old_values_when_state_write_fails(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from fastapi import HTTPException

    shadow = _shadow(db, user, content="old text", topic_tag="old-tag")
    post = make_session_post(post="old text", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)
    db.commit()

    async def lost_state_write(**_kwargs):
        raise HTTPException(status_code=503, detail="Lease lost")

    monkeypatch.setattr("app.services.sessions.posts.update_session_state", lost_state_write)
    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"post": "new text", "topic_tag": "new-tag"}, headers=as_user,
    )

    assert response.status_code == 503
    db.refresh(shadow)
    assert (shadow.content, shadow.topic_tag) == ("old text", "old-tag")
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "old text"


def test_customize_run_holds_task_slot_until_runner_returns(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services import agent_runner
    from app.services.task_redis import get_session_task

    post = make_post(db, user, status="draft")
    seen = []

    async def fake_run(session_id, user_id, _message, *, run_token, **_kw):
        seen.append((str(user_id), session_id, get_session_task(session_id), run_token,
                     bool(fake_redis.exists(f"task:hb:{run_token}"))))
        return {"billable": False}

    monkeypatch.setattr(agent_runner, "run_agent", fake_run)
    monkeypatch.setattr("app.services.plan_limits.check_chat_credits", lambda *_args: None)
    response = client.post(
        "/api/posts/customize", json={"post_id": str(post.id)}, headers=as_user,
    )

    assert response.status_code == 200, response.text
    assert len(seen) == 1 and seen[0][2] == seen[0][3] and seen[0][4]
    assert get_session_task(seen[0][1]) is None


def test_customize_slot_inspection_runs_off_the_request_loop(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    """Redis/Celery liveness checks run serially before any session is created."""
    import asyncio

    from app.services import agent_runner
    from app.services.sessions import post_customize

    post = make_post(db, user, status="draft")
    original = post_customize.reserve_customize_slot
    execution = []

    def reserve(owner_id, session_id):
        assert fake_adk.session_ids(owner_id) == []
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            execution.append("worker")
        else:
            execution.append("event_loop")
        return original(owner_id, session_id)

    async def run(*_args, **_kwargs):
        return {"billable": False}

    monkeypatch.setattr(post_customize, "reserve_customize_slot", reserve)
    monkeypatch.setattr(agent_runner, "run_agent", run)
    monkeypatch.setattr("app.services.plan_limits.check_chat_credits", lambda *_args: None)
    response = client.post(
        "/api/posts/customize", json={"post_id": str(post.id)}, headers=as_user,
    )

    assert response.status_code == 200, response.text
    assert execution == ["worker"]
    assert len(fake_adk.session_ids(user.id)) == 1


def test_customize_carries_the_accounts_x_tier_into_the_first_turn(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    """The customize turn runs before any send-message refresh, so it needs
    the per-account block (a free X account's 280 cap reads its verified_type)."""
    from app.services import agent_runner

    account = make_x_connection(db, user, verified_type="none")
    post = make_post(db, user, status="draft", social_connection_id=account.id)
    seen = []

    async def fake_run(session_id, user_id, _message, *, run_token, **_kw):
        seen.append(fake_adk.raw_state(user_id, session_id))
        return {"billable": False}

    monkeypatch.setattr(agent_runner, "run_agent", fake_run)
    monkeypatch.setattr("app.services.plan_limits.check_chat_credits", lambda *_args: None)
    response = client.post("/api/posts/customize", json={"post_id": str(post.id)}, headers=as_user)

    assert response.status_code == 200, response.text
    assert seen[0]["social_connection_platform"] == "x"
    assert seen[0]["_social_connection_data"]["verified_type"] == "none"


def test_customize_refused_global_slot_creates_no_session_or_shadow(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services.task_redis import try_acquire_user_task

    post = make_post(db, user, status="draft")
    monkeypatch.setattr("app.services.plan_limits.check_chat_credits", lambda *_args: None)
    for index in range(3):
        assert try_acquire_user_task(str(user.id), f"occupied-{index}", f"task-{index}")
    sessions_before = fake_adk.session_ids(user.id)
    shadows_before = db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count()

    response = client.post("/api/posts/customize", json={"post_id": str(post.id)}, headers=as_user)

    assert response.status_code == 409
    assert "concurrent chats reached" in response.json()["detail"]
    assert fake_adk.session_ids(user.id) == sessions_before
    assert db.query(Post).filter(Post.user_id == user.id, Post.status == "session_shadow").count() == shadows_before


def test_customize_reclaims_expired_set_members_before_global_cap(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services import agent_runner

    post = make_post(db, user, status="draft")
    for index in range(3):
        fake_redis.sadd(f"task:user:{user.id}", f"expired-{index}")
    monkeypatch.setattr("app.services.plan_limits.check_chat_credits", lambda *_args: None)

    async def fake_run(*_args, **_kwargs):
        return {"billable": False}

    monkeypatch.setattr(agent_runner, "run_agent", fake_run)
    response = client.post("/api/posts/customize", json={"post_id": str(post.id)}, headers=as_user)

    assert response.status_code == 200
    assert fake_redis.smembers(f"task:user:{user.id}") == set()


def test_session_put_saves_modal_platform_settings_and_event_date_once(
    client, db, fake_adk, user, as_user, fake_redis,
):
    account = make_x_connection(db, user)
    shadow = _shadow(db, user, content="before", social_connection_id=account.id)
    post = make_session_post(post="before", db_post_id=str(shadow.id), social_connection_id=str(account.id))
    sid = _seed(fake_adk, user, post)

    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={
            "post": "after",
            "event_date": "2026-11-01T09:00:00Z",
            "connection_platform_settings": {
                str(account.id): {"community_id": "community-7", "share_with_followers": False}
            },
        },
        headers=as_user,
    )

    assert response.status_code == 200, response.text
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert saved["post"] == "after"
    assert saved["per_connection_settings"][str(account.id)]["community_id"] == "community-7"
    assert saved["per_connection_settings"][str(account.id)]["share_with_followers"] is False
    assert saved["event_date"] == "2026-11-01T09:00:00+00:00"
    db.refresh(shadow)
    assert shadow.content == "after"
    assert shadow.per_connection_settings == saved["per_connection_settings"]
    assert shadow.event_date.isoformat() == saved["event_date"]


def test_shadow_creation_carries_session_event_date_saved_before_media(
    client, db, fake_adk, user, as_user, fake_redis,
):
    post = make_session_post(post="scheduled idea")
    sid = _seed(fake_adk, user, post)
    edited = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"event_date": "2026-11-01T09:00:00Z"}, headers=as_user,
    )
    assert edited.status_code == 200, edited.text

    created = client.post(
        "/api/posts/session-shadow",
        json={"session_id": sid, "session_post_id": post["id"]}, headers=as_user,
    )
    assert created.status_code == 201, created.text
    shadow = db.query(Post).filter(Post.id == uuid.UUID(created.json()["db_post_id"])).one()
    assert shadow.event_date.isoformat() == "2026-11-01T09:00:00+00:00"


def test_update_post_turns_a_single_post_into_a_thread_with_per_part_media(
    client, db, fake_adk, user, as_user, fake_redis
):
    """`get_thread_parts_media` reads segments, so each part's media has to be
    re-homed onto the matching segment — otherwise every attachment publishes on
    part 1."""
    shadow = _shadow(db, user, content="one")
    media = [make_post_media(db, shadow, position=i) for i in range(3)]
    db.flush()
    post = make_session_post(post="one", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={
            "parts": [
                {"content": "one", "media_ids": [str(media[0].id)]},
                {"content": "two", "media_ids": [str(media[1].id)]},
                {"content": "three", "media_ids": [str(media[2].id)]},
            ]
        },
        headers=as_user,
    )
    assert resp.status_code == 200

    state_post = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert state_post["parts"] == ["one", "two", "three"]
    assert state_post["is_thread"] is True

    db.refresh(shadow)
    segments = sorted(shadow.segments, key=lambda s: s.position)
    assert [s.content for s in segments] == ["two", "three"]
    for m in media:
        db.refresh(m)
    assert media[0].segment_id is None
    assert media[1].segment_id == segments[0].id
    assert media[2].segment_id == segments[1].id


def test_update_post_collapses_a_thread_back_to_one_post(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Going thread -> single must not leave orphan segments (they would
    publish as extra tweets) and must take the removed part's media with them."""
    shadow = _shadow(db, user, content="one", is_thread=True)
    segment = make_post_segment(db, shadow, content="two", position=1)
    dropped = make_post_media(db, shadow, segment_id=segment.id)
    db.flush()
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, db_post_id=str(shadow.id)
    )
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "just one"}]},
        headers=as_user,
    )
    assert resp.status_code == 200

    state_post = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert state_post["parts"] is None
    assert state_post["is_thread"] is False

    db.refresh(shadow)
    assert shadow.segments == []
    assert db.query(PostMedia).filter(PostMedia.id == dropped.id).count() == 0


def test_failed_thread_edit_keeps_video_rows_object_and_original_state(
    client, db, fake_adk, user, as_user, fake_redis, r2, monkeypatch,
):
    from copy import deepcopy
    from fastapi import HTTPException
    from app.config import settings
    from app.services.r2_storage import head_object

    shadow = _shadow(db, user, content="one", is_thread=True)
    video_part = make_post_segment(db, shadow, content="two", position=1)
    kept_part = make_post_segment(db, shadow, content="three", position=2)
    video = make_post_media(db, shadow, media_type="video", segment_id=video_part.id)
    r2.put_object(Bucket=settings.r2_bucket_name, Key=video.r2_key, Body=b"video")
    post = make_session_post(
        post="one", parts=["one", "two", "three"], is_thread=True,
        db_post_id=str(shadow.id),
    )
    sid = _seed(fake_adk, user, post)
    db.commit()
    before = deepcopy(fake_adk.raw_state(user.id, sid))

    async def lost_state_write(**_kwargs):
        raise HTTPException(status_code=503, detail="Lease lost")

    monkeypatch.setattr("app.services.sessions.posts.update_session_state", lost_state_write)
    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [
            {"content": "one"},
            {"id": str(kept_part.id), "content": "three", "media_ids": []},
        ]},
        headers=as_user,
    )

    assert response.status_code == 503
    assert fake_adk.raw_state(user.id, sid) == before
    db.refresh(shadow)
    assert [seg.id for seg in sorted(shadow.segments, key=lambda seg: seg.position)] == [
        video_part.id, kept_part.id,
    ]
    assert db.query(PostMedia).filter(PostMedia.id == video.id).count() == 1
    assert head_object(video.r2_key) is not None


def test_thread_edit_commits_shadow_when_adk_write_landed_but_reply_failed(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services.sessions import posts as posts_service
    from app.services.sessions import post_shadow_commit

    shadow = _shadow(db, user, content="one", is_thread=True)
    segment = make_post_segment(db, shadow, content="two", position=1)
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, db_post_id=str(shadow.id),
    )
    sid = _seed(fake_adk, user, post)
    db.commit()
    real_state_write = posts_service.update_session_state
    real_read = post_shadow_commit.get_session
    rereads = []

    async def observe_reread(*args, **kwargs):
        rereads.append(kwargs.get("with_events"))
        return await real_read(*args, **kwargs)

    async def landed_then_raise(*args, **kwargs):
        await real_state_write(*args, **kwargs)
        raise RuntimeError("ADK reply lost")

    monkeypatch.setattr(posts_service, "update_session_state", landed_then_raise)
    monkeypatch.setattr(post_shadow_commit, "get_session", observe_reread)
    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "changed"}]}, headers=as_user,
    )

    assert response.status_code == 200
    assert rereads == [True]
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "changed"
    db.refresh(shadow)
    assert shadow.content == "changed"
    assert db.query(Post).filter(Post.id == shadow.id).one().segments == []
    assert db.query(PostMedia).filter(PostMedia.segment_id == segment.id).count() == 0


def test_successful_thread_edit_deletes_only_removed_video_after_commit(
    client, db, fake_adk, user, as_user, fake_redis, r2,
):
    from app.config import settings
    from app.services.r2_storage import head_object

    shadow = _shadow(db, user, content="one", is_thread=True)
    dropped_part = make_post_segment(db, shadow, content="two", position=1)
    kept_part = make_post_segment(db, shadow, content="three", position=2)
    dropped_video = make_post_media(db, shadow, media_type="video", segment_id=dropped_part.id)
    kept_video = make_post_media(db, shadow, media_type="video", segment_id=kept_part.id)
    for media in (dropped_video, kept_video):
        r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"video")
    post = make_session_post(
        post="one", parts=["one", "two", "three"], is_thread=True,
        db_post_id=str(shadow.id),
    )
    sid = _seed(fake_adk, user, post)
    db.commit()

    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [
            {"content": "one"},
            {"id": str(kept_part.id), "content": "three", "media_ids": [str(kept_video.id)]},
        ]},
        headers=as_user,
    )

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["parts"] == ["one", "three"]
    assert db.query(PostMedia).filter(PostMedia.id == dropped_video.id).count() == 0
    assert db.query(PostMedia).filter(PostMedia.id == kept_video.id).count() == 1
    assert head_object(dropped_video.r2_key) is None
    assert head_object(kept_video.r2_key) is not None


def test_thread_db_commit_failure_restores_original_adk_and_keeps_video(
    client, db, fake_adk, user, as_user, fake_redis, r2, monkeypatch,
):
    from copy import deepcopy
    from app.config import settings
    from app.services.r2_storage import head_object
    from app.services.sessions import posts as posts_service

    shadow = _shadow(db, user, content="one", is_thread=True)
    segment = make_post_segment(db, shadow, content="two", position=1)
    video = make_post_media(db, shadow, media_type="video", segment_id=segment.id)
    r2.put_object(Bucket=settings.r2_bucket_name, Key=video.r2_key, Body=b"video")
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, db_post_id=str(shadow.id),
    )
    sid = _seed(fake_adk, user, post)
    db.commit()
    before = deepcopy(fake_adk.raw_state(user.id, sid))
    real_commit = db.commit
    real_state_write = posts_service.update_session_state
    writes = []

    def fail_once():
        monkeypatch.setattr(db, "commit", real_commit)
        raise RuntimeError("DB commit failed before landing")

    async def record_state_write(*args, **kwargs):
        writes.append(kwargs.get("state_delta"))
        return await real_state_write(*args, **kwargs)

    monkeypatch.setattr(db, "commit", fail_once)
    monkeypatch.setattr(posts_service, "update_session_state", record_state_write)
    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "changed"}]}, headers=as_user,
    )

    assert response.status_code == 500
    assert len(writes) == 2
    after = fake_adk.raw_state(user.id, sid)
    assert after.pop("_last_change", None) is None  # the edit's undo record went back with it
    assert after == before
    assert db.query(PostMedia).filter(PostMedia.id == video.id).count() == 1
    assert head_object(video.r2_key) is not None


def test_thread_db_commit_reply_failure_keeps_adk_when_write_landed(
    client, db, fake_adk, user, as_user, fake_redis, r2, monkeypatch,
):
    from datetime import datetime, timedelta, timezone
    from app.config import settings
    from app.services.r2_storage import head_object
    from app.services import r2_storage
    from app.services.sessions import posts as posts_service

    shadow = _shadow(db, user, content="one", is_thread=True)
    segment = make_post_segment(db, shadow, content="two", position=1)
    video = make_post_media(db, shadow, media_type="video", segment_id=segment.id)
    r2.put_object(Bucket=settings.r2_bucket_name, Key=video.r2_key, Body=b"video")
    post = make_session_post(
        post="one", parts=["one", "two"], is_thread=True, db_post_id=str(shadow.id),
    )
    sid = _seed(fake_adk, user, post)
    db.commit()
    real_commit = db.commit
    real_state_write = posts_service.update_session_state
    real_delete = r2_storage.delete_objects
    delete_calls = []
    writes = []

    def first_delete_reply_is_lost(keys):
        delete_calls.append(list(keys))
        if len(delete_calls) > 1:
            real_delete(keys)

    def land_then_raise():
        monkeypatch.setattr(db, "commit", real_commit)
        real_commit()
        # A media upload without a Studio lease can add a row after this edit.
        # An unleased draft PUT can also bump updated_at. Neither may make the
        # commit probe misclassify the landed Studio-only edit marker.
        make_post_media(db, shadow, status="pending")
        shadow.updated_at = datetime.now(timezone.utc) + timedelta(days=1)
        real_commit()
        raise RuntimeError("reply lost after commit")

    async def record_state_write(*args, **kwargs):
        writes.append(kwargs.get("state_delta"))
        return await real_state_write(*args, **kwargs)

    monkeypatch.setattr(db, "commit", land_then_raise)
    monkeypatch.setattr(posts_service, "update_session_state", record_state_write)
    monkeypatch.setattr(r2_storage, "delete_objects", first_delete_reply_is_lost)
    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "changed"}], "event_date": "2026-11-01T09:00:00"},
        headers=as_user,
    )

    assert response.status_code == 200
    assert len(writes) == 1
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "changed"
    assert db.query(Post).filter(Post.id == shadow.id).one().content == "changed"
    assert db.query(Post).filter(Post.id == shadow.id).one().studio_edit_revision is not None
    assert db.query(PostMedia).filter(PostMedia.post_id == shadow.id).count() == 1
    assert db.query(Post).filter(Post.id == shadow.id).one().segments == []
    assert db.query(PostMedia).filter(PostMedia.id == video.id).count() == 0
    assert len(delete_calls) == 2
    assert head_object(video.r2_key) is None


def test_failed_adk_compensation_never_writes_without_edit_lease(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch,
):
    from app.services.sessions import posts as posts_service
    from fastapi import HTTPException

    shadow = _shadow(db, user, content="old")
    post = make_session_post(post="old", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)
    db.commit()
    real_commit = db.commit
    real_state_write = posts_service.update_session_state
    tokens = []

    def fail_once():
        monkeypatch.setattr(db, "commit", real_commit)
        raise RuntimeError("DB commit failed")

    async def lose_lease_on_compensation(*args, **kwargs):
        tokens.append(kwargs.get("edit_lease_token"))
        if len(tokens) == 2:
            raise HTTPException(status_code=503, detail="Lease lost")
        return await real_state_write(*args, **kwargs)

    monkeypatch.setattr(db, "commit", fail_once)
    monkeypatch.setattr(posts_service, "update_session_state", lose_lease_on_compensation)
    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}", json={"post": "new"}, headers=as_user,
    )

    assert response.status_code == 503
    assert len(tokens) == 2 and tokens[0] == tokens[1] and tokens[0]
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "new"
    assert db.query(Post).filter(Post.id == shadow.id).one().content == "old"


def test_update_post_rejects_a_multipart_ghost_post(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Meta's ghost (unlisted) posts are single-part only; accepting a thread
    here produces content the publisher cannot deliver."""
    post = make_session_post(post="one", is_ghost=True)
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "one"}, {"content": "two"}]},
        headers=as_user,
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Ghost posts must be a single text post"
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["post"] == "one"


def test_update_post_rejects_a_thread_on_a_platform_without_threads(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Only a network whose registry entry threads takes several parts. The FE
    gates it, but the API is the last line — a LinkedIn thread would fail at publish
    time, after scheduling."""
    conn = make_linkedin_connection(db, user)
    post = make_session_post(post="one", social_connection_id=str(conn.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"parts": [{"content": "one"}, {"content": "two"}]},
        headers=as_user,
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "LinkedIn does not support multipart posts"
    assert fake_adk.raw_state(user.id, sid)["posts"][0].get("parts") is None


def test_update_post_rejects_variant_overrides_for_a_foreign_connection(
    client, db, fake_adk, user, as_user, second_user, fake_redis
):
    """Per-account variants are keyed by connection id. Accepting an id the
    caller does not own would store content under another tenant's account and
    publish it there on the next multi-publish."""
    theirs = make_x_connection(db, second_user)
    post = make_session_post(post="one")
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"connection_content_overrides": {str(theirs.id): "variant for them"}},
        headers=as_user,
    )
    assert resp.status_code == 400
    assert "unavailable" in resp.json()["detail"]
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["per_connection_settings"] == {}


def test_update_post_refuses_an_own_text_change_for_an_account_already_sent(
    client, db, fake_adk, user, as_user, fake_redis
):
    """The card's "Update to the shared text" on All wiped a
    LinkedIn version that had already gone out. An account the card went out to keeps
    the text it took (set or cleared); an account still to go may change."""
    x = make_x_connection(db, user)
    li = make_linkedin_connection(db, user)
    own = {str(li.id): {"target": True, "content_override": "posted LinkedIn text"}, str(x.id): {}}
    shadow = _shadow(db, user, content="shared", social_connection_id=x.id, per_connection_settings=own)
    make_scheduled_post(db, user, shadow, li, status="published")
    db.commit()
    post = make_session_post(post="shared", db_post_id=str(shadow.id), social_connection_id=str(x.id),
                             per_connection_settings=own)
    sid = _seed(fake_adk, user, post)
    url = f"/api/sessions/{sid}/posts/{post['id']}"

    for body in ({"connection_content_overrides": {str(li.id): None}},
                 {"connection_parts_overrides": {str(li.id): None}},
                 {"connection_content_overrides": {str(li.id): "new words"}}):
        resp = client.put(url, json=body, headers=as_user)
        assert resp.status_code == 409, resp.text
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert saved["per_connection_settings"][str(li.id)]["content_override"] == "posted LinkedIn text"

    ok = client.put(url, json={"connection_content_overrides": {str(x.id): "X only"}}, headers=as_user)
    assert ok.status_code == 200, ok.text


def test_update_post_rejects_a_malformed_override_key(
    client, db, fake_adk, user, as_user, fake_redis
):
    """The keys are parsed as UUIDs; a non-UUID must be a 400, not the 500 an
    unguarded `UUID()` would raise."""
    post = make_session_post(post="one")
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"connection_content_overrides": {"not-a-uuid": "x"}},
        headers=as_user,
    )
    assert resp.status_code == 400
    assert "invalid" in resp.json()["detail"]


def test_update_post_reloads_per_account_settings_when_switching_connection(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Topic tag / community / ghost are per-account. Switching accounts must
    load the target's stored values and keep the previous account's, or the user
    silently publishes with the wrong account's settings."""
    conn_a = make_x_connection(db, user)
    conn_b = make_x_connection(db, user)
    post = make_session_post(
        post="one",
        social_connection_id=str(conn_a.id),
        topic_tag="tag-a",
        community_id="comm-a",
        per_connection_settings={
            str(conn_a.id): {"topic_tag": "tag-a", "community_id": "comm-a"},
            str(conn_b.id): {"topic_tag": "tag-b", "community_id": "comm-b", "is_ghost": True},
        },
    )
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"social_connection_id": str(conn_b.id)},
        headers=as_user,
    )
    assert resp.status_code == 200

    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert stored["social_connection_id"] == str(conn_b.id)
    assert stored["topic_tag"] == "tag-b"
    assert stored["community_id"] == "comm-b"
    assert stored["is_ghost"] is True
    assert stored["per_connection_settings"][str(conn_a.id)]["topic_tag"] == "tag-a"


def test_update_post_writes_a_per_account_field_to_both_places(
    client, db, fake_adk, user, as_user, fake_redis
):
    """The top-level value is what the current account publishes with; the map
    entry is what survives a switch away and back."""
    conn = make_x_connection(db, user)
    post = make_session_post(post="one", social_connection_id=str(conn.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"topic_tag": "Politics"},
        headers=as_user,
    )
    assert resp.status_code == 200

    stored = fake_adk.raw_state(user.id, sid)["posts"][0]
    assert stored["topic_tag"] == "Politics"
    assert stored["per_connection_settings"][str(conn.id)]["topic_tag"] == "Politics"


def test_update_post_rejects_a_connection_owned_by_another_user(
    client, db, fake_adk, user, as_user, second_user, fake_redis
):
    """`connection_content_overrides` is ownership-checked; the plain
    `social_connection_id` on the same request is not. It reaches
    `db_post.social_connection_id` unvalidated, so a guessed id targets another
    tenant's account for publishing."""
    theirs = make_x_connection(db, second_user)
    shadow = _shadow(db, user, content="one")
    post = make_session_post(post="one", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"social_connection_id": str(theirs.id)},
        headers=as_user,
    )
    assert resp.status_code in (400, 404)
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["social_connection_id"] is None


def test_update_post_does_not_return_200_with_a_diverged_shadow(
    client, db, fake_adk, user, as_user, fake_redis, monkeypatch
):
    """Invariant 5. When the shadow write fails, the edit must fail with it: a
    200 would tell the user their text saved while the row that actually publishes
    still holds the old copy. Neither side may keep half the edit.

    (The dangling-`social_connection_id` route into this used to be the reachable
    one; I62's ownership check now rejects that request outright, so the failure is
    injected on the shadow write itself instead.)
    """
    shadow = _shadow(db, user, content="old text")
    post = make_session_post(post="old text", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)
    db.commit()  # route code will rollback(); keep the arrangement out of it

    def boom(*args, **kwargs):
        raise RuntimeError("shadow write failed")

    monkeypatch.setattr("app.services.sessions.posts.apply_thread_parts", boom)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"post": "new text", "parts": [{"content": "new text", "media_ids": []}]},
        headers=as_user,
    )
    assert resp.status_code == 500

    state_content = fake_adk.raw_state(user.id, sid)["posts"][0]["post"]
    shadow_content = db.query(Post).filter(Post.id == shadow.id).one().content
    assert shadow_content == "old text"  # publishable row untouched
    assert state_content == shadow_content  # …and not diverged from the draft


def test_update_post_404s_for_an_unknown_post_id(client, db, fake_adk, user, as_user, fake_redis):
    """The post id comes from the URL; an id not in this session's state must
    not fall through to a 200 that silently does nothing."""
    post = make_session_post()
    sid = _seed(fake_adk, user, post)
    resp = client.put(
        f"/api/sessions/{sid}/posts/{uuid.uuid4()}", json={"post": "x"}, headers=as_user
    )
    assert resp.status_code == 404


def test_update_post_404s_on_another_users_session(
    client, db, fake_adk, as_user, second_user, fake_redis
):
    """Editing a foreign session would rewrite the victim's draft and their
    shadow row in one call."""
    post = make_session_post(post="theirs")
    sid = _seed(fake_adk, second_user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}", json={"post": "mine now"}, headers=as_user
    )
    assert resp.status_code == 404
    assert fake_adk.raw_state(second_user.id, sid)["posts"][0]["post"] == "theirs"


# --------------------------------------------------------------------------- #
# DELETE /{session_id}/posts/{post_id}
# --------------------------------------------------------------------------- #
def test_delete_post_archives_it_with_its_shadow_and_media(
    client, db, fake_adk, user, as_user, fake_redis, r2
):
    """Soft removal keeps the media-backed shadow for Undo and History."""
    shadow = _shadow(db, user)
    media = make_post_media(db, shadow)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"x")
    db.flush()
    post = make_session_post(db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    resp = client.delete(f"/api/sessions/{sid}/posts/{post['id']}", headers=as_user)
    assert resp.status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"] == []
    assert len(state["archived_posts"]) == 1
    archived = state["archived_posts"][0]
    assert archived["archived_at"] is not None
    assert archived["parent_id"] == post["id"]
    assert archived["db_post_id"] == str(shadow.id)
    assert state["selected_post_id"] is None

    assert db.query(Post).filter(Post.id == shadow.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.head_object(Bucket="postory-media", Key=media.r2_key)["ContentLength"] == 1

    restored = client.post(f"/api/sessions/{sid}/posts/{post['id']}/restore", headers=as_user)
    assert restored.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["db_post_id"] == str(shadow.id)
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert r2.head_object(Bucket="postory-media", Key=media.r2_key)["ContentLength"] == 1


def test_soft_remove_of_a_shadow_with_pending_delivery_cancels_it(
    client, db, fake_adk, user, as_user, fake_redis
):
    """a card linked by ``db_post_id`` alone was refused (409) for an
    ordinary pending schedule; its delivery is cancelled now, the card archived beside it (a
    delivery out now still refuses: ``test_archive_never_leaves_delivery``)."""
    from app.models.scheduled_post import ScheduledPost

    shadow = _shadow(db, user)
    connection = make_x_connection(db, user)
    row = make_scheduled_post(db, user, shadow, connection, status="pending")
    post = make_session_post(db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)

    response = client.delete(f"/api/sessions/{sid}/posts/{post['id']}", headers=as_user)

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"] == []
    assert fake_adk.raw_state(user.id, sid)["archived_posts"][0]["cancelled_delivery_ids"] == [str(row.id)]
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    assert db.query(Post).filter(Post.id == shadow.id).count() == 1


def test_soft_remove_of_a_scheduled_post_with_pending_delivery_cancels_it(
    client, db, fake_adk, user, as_user, fake_redis,
):
    from app.models.scheduled_post import ScheduledPost

    scheduled = make_post(db, user, status="scheduled")
    connection = make_x_connection(db, user)
    row = make_scheduled_post(db, user, scheduled, connection, status="pending")
    post = make_session_post(db_post_id=str(scheduled.id))
    sid = _seed(fake_adk, user, post)

    response = client.delete(f"/api/sessions/{sid}/posts/{post['id']}", headers=as_user)

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["archived_posts"][0]["db_post_id"] == str(scheduled.id)
    db.expire_all()
    assert db.get(ScheduledPost, row.id).status == "cancelled"
    assert db.get(Post, scheduled.id).status == "archived"


def test_restore_keeps_owned_scheduled_post_link(
    client, db, fake_adk, user, as_user, fake_redis,
):
    scheduled = make_post(db, user, status="scheduled")
    post = make_session_post(archived_at="2026-01-01T00:00:00+00:00", db_post_id=str(scheduled.id))
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[], archived_posts=[post]))

    response = client.post(f"/api/sessions/{sid}/posts/{post['id']}/restore", headers=as_user)

    assert response.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["db_post_id"] == str(scheduled.id)


def test_hard_archive_removes_chat_card_but_keeps_published_history(
    client, db, fake_adk, user, as_user, fake_redis, r2
):
    """Post now removes the Studio card, but its published row and media
    remain the user's delivery history outside Studio."""
    published = make_post(db, user, status="archived")
    connection = make_x_connection(db, user)
    delivery = make_scheduled_post(db, user, published, connection, status="published")
    media = make_post_media(db, published)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"x")
    db.flush()
    post = make_session_post(db_post_id=str(published.id))
    sid = _seed(fake_adk, user, post)

    resp = client.delete(
        f"/api/sessions/{sid}/posts/{post['id']}", params={"hard": "true"}, headers=as_user
    )
    assert resp.status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert state["posts"] == []
    assert state["archived_posts"] == []
    assert db.query(Post).filter(Post.id == published.id).count() == 1
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 1
    assert db.query(type(delivery)).filter(type(delivery).id == delivery.id).count() == 1
    assert r2.head_object(Bucket="postory-media", Key=media.r2_key)["ContentLength"] == 1


def test_delete_post_leaves_a_selection_that_points_elsewhere(
    client, db, fake_adk, user, as_user, fake_redis
):
    """Deleting one draft must not silently move the agent's focus onto
    another — the next turn would edit a post the user never selected."""
    kept, removed = make_session_post(), make_session_post()
    sid = fake_adk.seed(
        user.id,
        state=make_session_state(posts=[kept, removed], selected_post_id=kept["id"]),
    )

    resp = client.delete(f"/api/sessions/{sid}/posts/{removed['id']}", headers=as_user)
    assert resp.status_code == 200
    assert fake_adk.raw_state(user.id, sid)["selected_post_id"] == kept["id"]


def test_delete_post_404s_and_spares_another_users_shadow(
    client, db, fake_adk, as_user, second_user, fake_redis
):
    """The cleanup half of this route looks up the shadow by id with no owner
    filter, so the ownership check on the session is the only thing stopping a
    stranger from deleting a publishable row."""
    shadow = _shadow(db, second_user)
    post = make_session_post(db_post_id=str(shadow.id))
    sid = _seed(fake_adk, second_user, post)

    resp = client.delete(f"/api/sessions/{sid}/posts/{post['id']}", headers=as_user)
    assert resp.status_code == 404
    assert db.query(Post).filter(Post.id == shadow.id).count() == 1
    assert fake_adk.raw_state(second_user.id, sid)["posts"][0]["id"] == post["id"]


# --------------------------------------------------------------------------- #
# restore / purge
# --------------------------------------------------------------------------- #
def test_restore_post_reactivates_it_unselected(client, db, fake_adk, user, as_user, fake_redis):
    """An old archived entry with a missing shadow gets a usable null id. It comes back unselected
    (a selection is the user's tick only)."""
    archived = make_session_post(archived_at="2026-01-01T00:00:00+00:00", db_post_id="stale")
    sid = fake_adk.seed(
        user.id, state=make_session_state(posts=[], archived_posts=[archived])
    )

    resp = client.post(
        f"/api/sessions/{sid}/posts/{archived['id']}/restore", headers=as_user
    )
    assert resp.status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert [p["id"] for p in state["posts"]] == [archived["id"]]
    assert state["posts"][0]["archived_at"] is None
    assert state["posts"][0]["db_post_id"] is None
    assert state["archived_posts"] == []
    assert not state.get("selected_post_id")


def test_restore_onto_a_one_post_board_ends_its_hidden_selection(client, db, fake_adk, user, as_user, fake_redis):
    """A one-post board shows no checkbox; restored beside a second post, its old selection would
    become a tick the user never made."""
    live = make_session_post()
    archived = make_session_post(archived_at="2026-01-01T00:00:00+00:00")
    sid = fake_adk.seed(user.id, state=make_session_state(
        posts=[live], archived_posts=[archived], selected_post_id=live["id"]))

    resp = client.post(f"/api/sessions/{sid}/posts/{archived['id']}/restore", headers=as_user)

    assert resp.status_code == 200
    assert resp.json()["selected_post_ids"] == []
    state = fake_adk.raw_state(user.id, sid)
    assert len(state["posts"]) == 2
    assert state["selected_post_id"] is None
    assert state["selected_post_ids"] == []


@pytest.mark.parametrize(
    "removed_before_restore,expected",
    [([], ["a", "b", "c"]), (["a"], ["b", "c"]), (["c"], ["a", "b"])],
)
def test_http_restore_reinserts_one_post_at_its_old_place(
    client, db, fake_adk, user, as_user, fake_redis, removed_before_restore, expected
):
    posts = [make_session_post(id=pid) for pid in ("a", "b", "c")]
    sid = fake_adk.seed(user.id, state=make_session_state(posts=posts))
    assert client.delete(f"/api/sessions/{sid}/posts/b", headers=as_user).status_code == 200
    for pid in removed_before_restore:
        assert client.delete(f"/api/sessions/{sid}/posts/{pid}", headers=as_user).status_code == 200

    response = client.post(f"/api/sessions/{sid}/posts/b/restore", headers=as_user)

    assert response.status_code == 200
    state = fake_adk.raw_state(user.id, sid)
    assert [p["id"] for p in state["posts"]] == expected
    restored = next(p for p in state["posts"] if p["id"] == "b")
    assert "restore_index" not in restored and "restore_before_id" not in restored


def test_http_restore_falls_back_to_old_index_when_next_card_is_gone(
    client, db, fake_adk, user, as_user, fake_redis
):
    posts = [make_session_post(id=pid) for pid in ("a", "b", "c")]
    sid = fake_adk.seed(user.id, state=make_session_state(posts=posts))
    assert client.delete(f"/api/sessions/{sid}/posts/b", headers=as_user).status_code == 200
    assert client.delete(f"/api/sessions/{sid}/posts/c?hard=true", headers=as_user).status_code == 200

    response = client.post(f"/api/sessions/{sid}/posts/b/restore", headers=as_user)

    assert response.status_code == 200
    assert [p["id"] for p in fake_adk.raw_state(user.id, sid)["posts"]] == ["a", "b"]


def test_restore_keeps_owned_shadow_and_clears_foreign_shadow(
    client, db, fake_adk, user, as_user, second_user, fake_redis
):
    owned = _shadow(db, user)
    foreign = _shadow(db, second_user)
    own_post = make_session_post(archived_at="2026-01-01T00:00:00+00:00", db_post_id=str(owned.id))
    foreign_post = make_session_post(archived_at="2026-01-01T00:00:00+00:00", db_post_id=str(foreign.id))
    sid = fake_adk.seed(user.id, state=make_session_state(posts=[], archived_posts=[own_post, foreign_post]))

    for post in (own_post, foreign_post):
        response = client.post(f"/api/sessions/{sid}/posts/{post['id']}/restore", headers=as_user)
        assert response.status_code == 200

    restored = {p["id"]: p for p in fake_adk.raw_state(user.id, sid)["posts"]}
    assert restored[own_post["id"]]["db_post_id"] == str(owned.id)
    assert restored[foreign_post["id"]]["db_post_id"] is None
    assert db.query(Post).filter(Post.id == foreign.id).count() == 1


def test_restore_post_404s_when_it_is_not_archived(client, db, fake_adk, user, as_user, fake_redis):
    """An active post id must not be "restored" into a duplicate entry."""
    post = make_session_post()
    sid = _seed(fake_adk, user, post)
    resp = client.post(f"/api/sessions/{sid}/posts/{post['id']}/restore", headers=as_user)
    assert resp.status_code == 404


def test_delete_archived_post_purges_only_that_entry(
    client, db, fake_adk, user, as_user, second_user, fake_redis, r2
):
    """Permanent history deletion — the active drafts and the other archived
    versions must survive it."""
    active = make_session_post()
    shadow = _shadow(db, user)
    media = make_post_media(db, shadow)
    r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"x")
    foreign = _shadow(db, second_user)
    doomed = make_session_post(archived_at="2026-01-02T00:00:00+00:00", db_post_id=str(shadow.id))
    kept = make_session_post(archived_at="2026-01-01T00:00:00+00:00", db_post_id=str(foreign.id))
    sid = fake_adk.seed(
        user.id,
        state=make_session_state(posts=[active], archived_posts=[doomed, kept]),
    )

    resp = client.delete(
        f"/api/sessions/{sid}/posts/{doomed['id']}/archived", headers=as_user
    )
    assert resp.status_code == 200

    state = fake_adk.raw_state(user.id, sid)
    assert [p["id"] for p in state["archived_posts"]] == [kept["id"]]
    assert [p["id"] for p in state["posts"]] == [active["id"]]
    assert db.query(Post).filter(Post.id == shadow.id).count() == 0
    assert db.query(PostMedia).filter(PostMedia.id == media.id).count() == 0
    assert db.query(Post).filter(Post.id == foreign.id).count() == 1


@pytest.mark.parametrize("with_media", [False, True])
def test_customize_finishes_prepare_transaction_before_adk_and_model(
    client, db, fake_adk, user, as_user, fake_redis, r2, monkeypatch, with_media,
):
    """Post snapshots survive rollback without a lazy ORM read reopening it."""
    from app.services import agent_runner
    from app.services.sessions import post_customize

    post = make_post(db, user, content="first", status="draft", is_thread=with_media)
    if with_media:
        segment = make_post_segment(db, post, content="second", position=1)
        media = make_post_media(db, post, segment_id=segment.id)
        r2.put_object(Bucket="postory-media", Key=media.r2_key, Body=b"media")
    observed = []
    real_create = post_customize.create_adk_session
    real_update = post_customize.update_session_state

    async def create(*args, **kwargs):
        observed.append(("create", db.in_transaction()))
        return await real_create(*args, **kwargs)

    async def update(*args, **kwargs):
        observed.append(("update", db.in_transaction()))
        return await real_update(*args, **kwargs)

    async def run(*_args, **_kwargs):
        observed.append(("model", db.in_transaction()))
        return {"billable": False}

    monkeypatch.setattr(post_customize, "create_adk_session", create)
    monkeypatch.setattr(post_customize, "update_session_state", update)
    monkeypatch.setattr(agent_runner, "run_agent", run)
    monkeypatch.setattr("app.services.plan_limits.check_chat_credits", lambda *_args: None)
    response = client.post(
        "/api/posts/customize", json={"post_id": str(post.id)}, headers=as_user,
    )

    assert response.status_code == 200, response.text
    expected = [("create", False)]
    if with_media:
        expected.append(("update", False))
    assert observed == [*expected, ("model", False)]


def test_update_post_saves_the_composers_channels_as_the_cards_accounts(
    client, db, fake_adk, user, as_user, fake_redis
):
    """review. A channel taken out in Edit & Schedule leaves the
    card: ``target_connection_ids`` is the ticked set. Bluesky loses its mark but
    keeps its version; Threads joins; the chat's own account (the card's main,
    named by the session) is never marked as its own extra account."""
    x, bluesky, threads = make_x_connection(db, user), make_bluesky_connection(db, user), make_threads_connection(db, user)
    shadow = _shadow(db, user, content="one", social_connection_id=x.id)
    settings = {str(bluesky.id): {"target": True, "content_override": "Bluesky version"}}
    # A post with its own accounts (a draft that follows the chat changes with the chat).
    post = make_session_post(post="one", db_post_id=str(shadow.id), per_connection_settings=settings,
                             own_accounts=True)
    sid = _seed(fake_adk, user, post, social_connection_id=str(x.id))

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"target_connection_ids": [str(x.id), str(threads.id)]},
        headers=as_user,
    )
    assert resp.status_code == 200, resp.text
    saved = fake_adk.raw_state(user.id, sid)["posts"][0]["per_connection_settings"]
    assert saved == {
        str(bluesky.id): {"content_override": "Bluesky version"},
        str(threads.id): {"target": True},
    }


def test_update_post_refuses_a_foreign_channel_in_its_accounts(
    client, db, fake_adk, user, as_user, second_user, fake_redis
):
    """Every id in ``target_connection_ids`` is the caller's: another
    tenant's account is a 400 and the card keeps its accounts."""
    theirs = make_x_connection(db, second_user)
    mine = make_bluesky_connection(db, user)
    settings = {str(mine.id): {"target": True}}
    post = make_session_post(post="one", per_connection_settings=settings)
    sid = _seed(fake_adk, user, post)

    resp = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}",
        json={"target_connection_ids": [str(theirs.id)]},
        headers=as_user,
    )
    assert resp.status_code == 400
    assert fake_adk.raw_state(user.id, sid)["posts"][0]["per_connection_settings"] == settings
