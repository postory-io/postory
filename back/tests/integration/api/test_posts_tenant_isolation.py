"""Tenant isolation on the two shadow-post surfaces that key off a *session-supplied*
post id: `POST /api/posts/from-session` and the post-run state handling in `run_agent`
(which, since the agent deletes nothing forever, must leave every shadow row in place).

Both take a `db_post_id` out of ADK session state — a value the caller can influence —
and both then reach for the `Post` row behind it. Neither is a resource route, so there
is no path parameter to gate: the only thing standing between user A and user B's row is
the `user_id` filter on that lookup.

The assertions are on the DB, never on the status code. `from-session` answers 201/200
either way (the draft is created regardless of whether media follows it), and the runner
has no HTTP surface at all, so a status-code assertion could not fail here.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from google.adk.events import Event
from google.genai import types

from app.config import settings
from app.models.post import Post
from app.models.post_media import PostMedia
from tests.factories import make_post, make_post_media
from tests.factories.adk_sessions import (  # noqa: F401  (fixture import)
    fake_adk,
    make_session_post,
    make_session_state,
)
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


# --------------------------------------------------------------------------- #
# POST /api/posts/from-session — the media copy must follow the ownership check
# --------------------------------------------------------------------------- #
def _peer_shadow_with_media(db, r2, owner):
    """A `session_shadow` Post owned by B, with one media row whose blob really
    exists in R2 — `copy_post_media` swallows a missing source and copies nothing,
    which would make this test pass for the wrong reason."""
    shadow = make_post(db, owner, content="peer draft", status="session_shadow")
    media = make_post_media(db, shadow, status="uploaded")
    db.commit()
    r2.put_object(Bucket=settings.r2_bucket_name, Key=media.r2_key, Body=b"peer-bytes")
    return shadow, media


def _from_session(client, headers, session_id, post_id):
    return client.post(
        "/api/posts/from-session",
        headers=headers,
        json={"session_id": session_id, "post_id": post_id},
    )


def test_from_session_does_not_copy_a_peers_shadow_media(
    client, db, r2, fake_adk, user, as_user, second_user
):
    """A's session post points at B's shadow. The draft is A's to create, but not one
    byte of B's media may ride along with it, nor come back in the answer under A's account."""
    peer_shadow, _ = _peer_shadow_with_media(db, r2, second_user)
    session_post = make_session_post(post="mine", db_post_id=str(peer_shadow.id))
    sid = fake_adk.seed(
        user.id,
        state=make_session_state(
            posts=[session_post], selected_post_id=session_post["id"]
        ),
    )

    response = _from_session(client, as_user, sid, session_post["id"])

    assert response.status_code == 200
    assert response.json()["post"]["media"] == []
    db.expire_all()
    copied = (
        db.query(PostMedia)
        .join(Post, Post.id == PostMedia.post_id)
        .filter(Post.user_id == user.id)
        .all()
    )
    assert copied == []


def test_from_session_still_copies_the_callers_own_shadow_media(
    client, db, r2, fake_adk, user, as_user
):
    """The happy path the fix must not cost: A's own shadow media is still cloned onto
    the new draft, with a fresh key under A's own prefix."""
    own_shadow, own_media = _peer_shadow_with_media(db, r2, user)
    session_post = make_session_post(post="mine", db_post_id=str(own_shadow.id))
    sid = fake_adk.seed(
        user.id,
        state=make_session_state(
            posts=[session_post], selected_post_id=session_post["id"]
        ),
    )

    response = _from_session(client, as_user, sid, session_post["id"])

    assert response.status_code == 200
    new_post_id = uuid.UUID(response.json()["post"]["id"])
    copied = db.query(PostMedia).filter(PostMedia.post_id == new_post_id).all()
    assert len(copied) == 1
    assert copied[0].r2_key != own_media.r2_key
    assert copied[0].user_id == user.id


# --------------------------------------------------------------------------- #
# run_agent post-run cleanup — `_shadow_posts_to_cleanup` is state, not a claim
# --------------------------------------------------------------------------- #
class _NoCloseSession:
    """The runner opens and closes its own DB session via `get_db()`. Hand it the
    test session with `close` disarmed, or the fixture's outer transaction (and with
    it every arranged row) goes away before the assertions run."""

    def __init__(self, session) -> None:
        self._session = session

    def close(self) -> None:
        pass

    def __getattr__(self, name):
        return getattr(self._session, name)


def _run_agent_env(monkeypatch, db, *, post_state: dict):
    """Patch every collaborator `run_agent` reaches for, leaving only its post-run
    shadow handling running against the real database."""
    from app.services import agent_runner

    class _Service:
        async def get_session(self, *, app_name, user_id, session_id, config=None):
            return SimpleNamespace(state=post_state)

    class _Runner:
        async def run_async(self, **kwargs):
            yield Event(
                author="consultant",
                content=types.Content(role="model", parts=[types.Part(text="ok")]),
            )

    async def _update(user_id, session_id, delta, *, with_events=True):
        return None

    monkeypatch.setattr(agent_runner, "get_session_service", lambda: _Service())
    monkeypatch.setattr(agent_runner, "update_session_state", _update)
    monkeypatch.setattr(agent_runner, "get_runner", lambda consultant_slug=None, **_: _Runner())
    monkeypatch.setattr(agent_runner, "track_generation", lambda *a: None)
    monkeypatch.setattr("app.database.get_db", lambda: iter([_NoCloseSession(db)]))


async def test_run_agent_leaves_shadow_posts_named_in_the_state_alone(
    monkeypatch, db, r2, fake_redis, user, second_user
):
    """An id in session state is only ever a claim of ownership. `_thread_shadow_sync`
    *rewrites* the row it looks up, so a peer id there would be a cross-tenant edit.
    A stale `_shadow_posts_to_cleanup` deletes nothing, B's or A's own, media included:
    the agent never deletes a post forever."""
    from app.services.agent_runner import run_agent

    edited, _ = _peer_shadow_with_media(db, r2, second_user)
    listed = [_peer_shadow_with_media(db, r2, owner) for owner in (second_user, user)]
    _run_agent_env(
        monkeypatch,
        db,
        post_state={
            "_shadow_posts_to_cleanup": [str(shadow.id) for shadow, _media in listed],
            "posts": [
                {
                    "id": "p1",
                    "post": "overwritten",
                    "parts": ["overwritten", "second part"],
                    "created_at": "2026-01-01T00:00:00",
                    "db_post_id": str(edited.id),
                }
            ],
            "_thread_shadow_sync": ["p1"],
        },
    )
    listed = [(shadow.id, media.id) for shadow, media in listed]

    await run_agent("sess-isolation", user.id, "hi")

    db.expire_all()
    assert db.get(Post, edited.id).content == "peer draft"
    for shadow_id, media_id in listed:
        assert db.get(Post, shadow_id) is not None
        assert db.get(PostMedia, media_id) is not None
