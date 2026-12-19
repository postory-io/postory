"""A chat edit of a saved card reaches its saved draft in the turn (fix 5).

An EDIT turn staged its update in session state only (``_pending_update:<id>``,
merged after the run) and a THREAD_EDIT turn wrote the board post directly, so a
saved or queued card's draft — what /drafts, Edit & Schedule and the publisher read
— kept the old text and versions until the next Save. ``edit_drafts.write_saved_drafts``
now writes it through the Save's path in the turn and marks the card saved at that
revision; a refusal (mid-publish) leaves the draft and says so in the reply.

Also: a reply line names its accounts in the accounts' own order, as the cards do
("on Threads, Bluesky"), never in a result's order.

``_write`` opens its own ``SessionLocal``; ``db.expire_all()`` makes this session see
what it wrote. No model is called.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.edit_drafts import PUBLISHING_NOTE, write_saved_drafts
from app.models.scheduled_post import ScheduledPost
from app.services.sessions.post_updates import merge_post_update
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_scheduled_post,
    make_threads_connection,
    make_x_connection,
)
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

LATER = "2030-01-01T00:00:00+00:00"


def _saved_card(draft, x, **extra):
    post = make_session_post(post="hello", social_connection_id=str(x.id), saved_draft_id=str(draft.id), **extra)
    post["saved_revision"] = post["updated_at"]
    return post


def _state(user, post, **extra):
    return {"_user_id": str(user.id), "posts": [post], "social_connection_id": post["social_connection_id"], **extra}


def _staged(post, content, **extra):
    return {"post_id": post["id"], "content": content, "updated_at": LATER, **extra}


def test_an_edit_turn_writes_a_saved_cards_draft_with_its_versions(db, user, fake_redis):
    x, threads = make_x_connection(db, user), make_threads_connection(db, user)
    draft = make_post(
        db, user, content="hello", status="draft", social_connection_id=x.id,
        per_connection_settings={str(threads.id): {"target": True, "content_override": "hello, Threads"}},
    )
    db.commit()
    post = _saved_card(draft, x, per_connection_settings={
        str(threads.id): {"target": True, "content_override": "hello, Threads"},
    })
    key = f"_pending_update:{post['id']}"
    state = _state(user, post, **{key: _staged(post, "edited", per_connection_settings={
        str(threads.id): {"target": True, "content_override": "edited, Threads"},
    })})

    notes = asyncio.run(write_saved_drafts(state))

    assert notes == []
    db.expire_all()
    assert draft.content == "edited"
    assert draft.per_connection_settings[str(threads.id)]["content_override"] == "edited, Threads"
    # The merge (runner or rescue) leaves the card saved at the edit's revision.
    assert state[key]["saved_revision"] == LATER
    merged = merge_post_update(post, state[key], LATER)
    assert merged["saved_revision"] == merged["updated_at"] == LATER


def test_an_edit_turn_writes_a_queued_cards_draft_and_keeps_its_delivery(db, user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    delivery = make_scheduled_post(
        db, user, draft, x, status="pending", scheduled_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db.commit()
    post = _saved_card(draft, x)
    key = f"_pending_update:{post['id']}"
    state = _state(user, post, **{key: _staged(post, "edited, still queued")})

    assert asyncio.run(write_saved_drafts(state)) == []

    db.expire_all()
    assert draft.content == "edited, still queued" and draft.status == "scheduled"
    assert db.get(ScheduledPost, delivery.id).status == "pending"
    assert state[key]["saved_revision"] == LATER


def test_a_thread_edit_turn_writes_the_draft_and_marks_the_board_post(db, user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="one", status="draft", social_connection_id=x.id)
    db.commit()
    post = _saved_card(draft, x)
    # The thread core wrote the board post directly (a new stamp, new parts).
    post.update(post="one", parts=["one", "two"], is_thread=True, updated_at=LATER)
    state = _state(user, post)

    assert asyncio.run(write_saved_drafts(state)) == []

    db.expire_all()
    assert [s.content for s in sorted(draft.segments, key=lambda s: s.position)][-1:] == ["two"]
    assert state["posts"][0]["saved_revision"] == LATER


def test_a_draft_mid_publish_keeps_its_text_and_the_reply_says_so(db, user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="scheduled", social_connection_id=x.id)
    make_scheduled_post(db, user, draft, x, status="publishing")
    db.commit()
    post = _saved_card(draft, x)
    key = f"_pending_update:{post['id']}"
    state = _state(user, post, **{key: _staged(post, "too late")})

    notes = asyncio.run(write_saved_drafts(state))

    assert notes == [PUBLISHING_NOTE]
    db.expire_all()
    assert draft.content == "hello"
    # The card stays ahead of its draft: a later Save copies the edit.
    assert "saved_revision" not in state[key]


def test_an_unsaved_or_unchanged_card_writes_nothing(db, user, fake_redis):
    x = make_x_connection(db, user)
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    unchanged = _saved_card(draft, x)
    unsaved = make_session_post(post="free", social_connection_id=str(x.id))
    state = {"_user_id": str(user.id), "posts": [unchanged, unsaved],
             f"_pending_update:{unsaved['id']}": _staged(unsaved, "free, edited")}

    assert asyncio.run(write_saved_drafts(state)) == []
    db.expire_all()
    assert draft.content == "hello"


def test_reply_lines_name_accounts_in_the_accounts_own_order(db, user):
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.graph.schedule_finalize import result_line
    from app.services.studio_plan import chat_connections, in_account_order

    x, threads, bluesky = make_x_connection(db, user), make_threads_connection(db, user), make_bluesky_connection(db, user)
    db.commit()
    # The chat lists Bluesky before Threads; the accounts list (and the cards) Threads first.
    chat = chat_connections(db, user, [x.id, bluesky.id, threads.id])
    names = {str(c.id): c.platform for c in in_account_order(db, user, chat)}
    assert list(names) == [str(x.id), str(threads.id), str(bluesky.id)]
    state = {SCHEDULE_ACCOUNTS_KEY: names}
    result = {"op": "schedule_next_slot", "ok": True, "code": "queued", "at": LATER,
              "connection_ids": [str(bluesky.id), str(threads.id)]}
    assert " on Threads, Bluesky — " in result_line(state, result, False)
