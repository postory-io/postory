"""Every wait of a post save for its row lock runs off the event loop (loop_safe_locks).

These routes are ``async def`` and take ``FOR UPDATE`` on the post: on the loop, a second
save of the same post freezes the worker the first needs to release it
(``integration/concurrency/test_overlapping_post_saves.py`` is the real contention).
Each lock-taking call is spied on: it ran, and no loop was running in its thread.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from tests.factories import make_post, make_x_connection
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _on_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@pytest.fixture()
def spy(monkeypatch):
    """``spy(module, name)`` keeps the real call and records where it ran."""
    seen: dict[str, bool] = {}

    def watch(module, name, stub=None):
        real = stub or getattr(module, name)

        def call(*args, **kwargs):
            seen[name] = seen.get(name, False) or _on_loop()
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, call)

    watch.seen = seen
    return watch


def _seed(fake_adk, user, post):
    return fake_adk.seed(user.id, state=make_session_state(posts=[post], selected_post_id=post["id"]))


def test_composer_save(client, db, user, as_user, spy):
    from app.services import posts as posts_service

    post = make_post(db, user, content="old", status="draft")
    db.commit()
    spy(posts_service, "update_post")

    response = client.put(f"/api/posts/{post.id}", json={"content": "new"}, headers=as_user)

    assert response.status_code == 200, response.text
    assert response.json()["content"] == "new"
    assert spy.seen == {"update_post": False}


def test_studio_card_edit_of_an_unsaved_post(client, db, fake_adk, user, as_user, fake_redis, spy):
    from app.services.publish import copy_edit
    from app.services.sessions import posts as card_posts

    shadow = make_post(db, user, content="one", status="session_shadow")
    db.commit()
    post = make_session_post(post="one", db_post_id=str(shadow.id))
    sid = _seed(fake_adk, user, post)
    spy(copy_edit, "capture")
    spy(copy_edit, "reconcile")
    spy(card_posts, "apply_thread_parts")
    spy(card_posts, "_swap_card_media", stub=lambda *args: None)

    response = client.put(
        f"/api/sessions/{sid}/posts/{post['id']}", headers=as_user,
        json={"parts": [{"content": "one"}, {"content": "two"}],
              "media_swaps": [{"media_id": str(uuid.uuid4()), "asset_id": str(uuid.uuid4())}]},
    )

    assert response.status_code == 200, response.text
    assert spy.seen == {"capture": False, "reconcile": False, "apply_thread_parts": False, "_swap_card_media": False}


@pytest.mark.parametrize("edit, calls", [
    ({"post": "new text"}, {"update_session_draft"}),
    ({"parts": [{"content": "one"}, {"content": "two"}]}, {"_saved_parts", "update_session_draft_accounts"}),
])
def test_studio_card_edit_of_a_saved_post(client, db, fake_adk, user, as_user, fake_redis, spy, edit, calls):
    from app.services import studio_drafts
    from app.services.sessions import posts as card_posts

    x = make_x_connection(db, user)
    draft = make_post(db, user, content="one", status="draft", social_connection_id=x.id)
    db.commit()
    post = make_session_post(post="one", social_connection_id=str(x.id), saved_draft_id=str(draft.id))
    sid = _seed(fake_adk, user, post)
    spy(studio_drafts, "update_session_draft")
    spy(studio_drafts, "update_session_draft_accounts")
    spy(card_posts, "_saved_parts")

    response = client.put(f"/api/sessions/{sid}/posts/{post['id']}", json=edit, headers=as_user)

    assert response.status_code == 200, response.text
    assert spy.seen == dict.fromkeys(calls, False)


def test_save_of_a_board_post_as_its_draft(client, db, fake_adk, user, as_user, fake_redis, spy):
    from app.services import studio_actions

    post = make_session_post(post="keep me")
    sid = _seed(fake_adk, user, post)
    db.commit()
    spy(studio_actions, "save_draft")

    response = client.post(
        "/api/posts/from-session", json={"session_id": sid, "post_id": post["id"]}, headers=as_user,
    )

    assert response.status_code == 200, response.text
    assert spy.seen == {"save_draft": False}


def test_a_draft_opened_in_a_new_chat(client, db, user, as_user, fake_adk, fake_redis, spy):  # noqa: F811
    """No lock here, but the same worker: the draft's media is copied in storage, and every
    other request of the process waited for it."""
    import app.services.media as media
    from app.services import studio_post_ops

    source = make_post(db, user, content="a draft")
    db.commit()
    spy(media, "copy_post_media")
    spy(studio_post_ops, "board_accounts")

    resp = client.post("/api/sessions", json={"message": "hello there", "source_post_id": str(source.id)}, headers=as_user)

    assert resp.status_code == 201, resp.text
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    assert state["posts"][0]["post"] == "a draft"
    assert state["selected_post_id"] == state["posts"][0]["id"]
    assert spy.seen == {"copy_post_media": False, "board_accounts": False}
