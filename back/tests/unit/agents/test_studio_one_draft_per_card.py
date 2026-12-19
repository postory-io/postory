"""A board card is one draft (Studio fix round 2, #1 and #3).

QA found Queue or Save after a board edit made a SECOND draft: ``saved_draft``
treated an edited board post as never saved. Now the edit updates that same draft
in place (``studio_drafts.update_session_draft``: text, parts, versions), and every
receipt names all the draft's accounts, not only its primary. Through the real
ops on the database (``run_plan`` gets the plan a model would return).
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import make_credit_purchase, make_user, make_x_connection
from tests.factories.connections import make_bluesky_connection, make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

REV1, REV2 = "2026-11-15T08:00:00+00:00", "2026-11-15T09:00:00+00:00"


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    threads = make_threads_connection(db, user, platform_user_id="2", platform_username="th")
    sky = make_bluesky_connection(db, user, platform_user_id="3", platform_username="sky.bsky.social")
    db.commit()
    return user, x, threads, sky


def _board(x, threads, sky, text: str, rev: str, saved_id=None, saved_rev=None) -> dict:
    post = {
        "id": "p1", "post": text, "parts": [text], "social_connection_id": str(x.id), "updated_at": rev,
        "per_connection_settings": {
            str(threads.id): {"target": True, "parts_override": [f"{text} (Threads)"]},
            str(sky.id): {"target": True, "parts_override": [f"{text} (Bluesky)"]},
        },
    }
    if saved_id:
        post.update(saved_draft_id=str(saved_id), saved_revision=saved_rev)
    return post


def _state(user, x, posts) -> dict:
    return {"_turn_message": "x", "_timezone": "UTC", "_user_id": str(user.id),
            "social_connection_id": str(x.id), "posts": posts}


def _plan(action: str) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": [{"action": action, "list": "board", "post_id": "p1"}]})


@pytest.mark.db
@pytest.mark.parametrize("action", ["save_draft", "schedule_next_slot"])
def test_an_edited_board_post_updates_its_draft_in_place(db, chat, action):
    user, x, threads, sky = chat
    first, saved = run_plan(str(user.id), _state(user, x, [_board(x, threads, sky, "Tea at noon", REV1)]),
                            _plan("save_draft"))
    assert [r["code"] for r in first] == ["draft_saved"]
    draft_id = saved["p1"]
    # Every account the draft is for, not only its primary (#3).
    assert set(first[0]["connection_ids"]) == {str(x.id), str(threads.id), str(sky.id)}

    edited = _board(x, threads, sky, "Coffee at one", REV2, saved_id=draft_id, saved_rev=REV1)
    results, saved = run_plan(str(user.id), _state(user, x, [edited]), _plan(action))

    assert results[0]["ok"], results
    assert results[0]["post_id"] == draft_id
    assert saved == {"p1": draft_id}
    db.expire_all()
    drafts = db.query(Post).filter(Post.user_id == user.id).all()
    assert [str(p.id) for p in drafts] == [draft_id]  # no second draft
    draft = drafts[0]
    assert draft.content == "Coffee at one"
    assert draft.per_connection_settings[str(threads.id)]["parts_override"] == ["Coffee at one (Threads)"]
    assert draft.per_connection_settings[str(sky.id)]["parts_override"] == ["Coffee at one (Bluesky)"]
    if action == "save_draft":
        assert results[0]["params"]["updated"] is True
        assert set(results[0]["connection_ids"]) == {str(x.id), str(threads.id), str(sky.id)}
    else:
        assert db.query(ScheduledPost).filter(ScheduledPost.post_id == draft.id).count() >= 1


@pytest.mark.db
def test_a_version_the_board_dropped_leaves_the_draft(db, chat):
    user, x, threads, sky = chat
    _results, saved = run_plan(str(user.id), _state(user, x, [_board(x, threads, sky, "Tea", REV1)]),
                               _plan("save_draft"))
    edited = _board(x, threads, sky, "Tea again", REV2, saved_id=saved["p1"], saved_rev=REV1)
    del edited["per_connection_settings"][str(sky.id)]

    results, _ = run_plan(str(user.id), _state(user, x, [edited]), _plan("save_draft"))

    assert set(results[0]["connection_ids"]) == {str(x.id), str(threads.id)}
    db.expire_all()
    assert str(sky.id) not in (db.query(Post).one().per_connection_settings or {})


@pytest.mark.db
@pytest.mark.parametrize("action", ["save_draft", "schedule_next_slot"])
def test_a_board_edit_keeps_the_waits_and_first_comment_set_in_edit_and_schedule(db, chat, action):
    """The Studio modal writes a thread's part waits and the first comment onto the
    card's draft (live). The card's Queue and Save re-save that draft from
    the board, which carries neither: they stay as the modal left them."""
    user, x, threads, sky = chat
    board = {**_board(x, threads, sky, "Tea", REV1), "parts": ["Tea", "More tea"], "is_thread": True}
    _results, saved = run_plan(str(user.id), _state(user, x, [board]), _plan("save_draft"))
    db.expire_all()
    draft = db.query(Post).one()
    draft.first_comment, draft.first_comment_delay_seconds = "Source: tea.example", 600
    draft.segments[0].delay_seconds = 3600
    db.commit()

    edited = {**board, "post": "Tea again", "parts": ["Tea again", "More tea, edited"], "updated_at": REV2,
              "saved_draft_id": saved["p1"], "saved_revision": REV1}
    results, _ = run_plan(str(user.id), _state(user, x, [edited]), _plan(action))

    assert results[0]["ok"], results
    db.expire_all()
    draft = db.query(Post).one()
    assert draft.content == "Tea again" and draft.segments[0].content == "More tea, edited"
    assert (draft.first_comment, draft.first_comment_delay_seconds) == ("Source: tea.example", 600)
    assert draft.segments[0].delay_seconds == 3600
