"""No second delivery while a Publish now is still out.

QA: a Studio card whose delayed thread was publishing (part 1 out, part 2 waiting)
still offered Queue, and its click queued a second copy — the thread would have
gone out twice. A card's own "Post to …" publishes its shadow (``db_post_id``),
which the board did not read, and a Queue then saved a NEW draft that passed the
per-post claim. These hold the fixes at their source:

* ``schedule_ops._Run.still_sending``: a board Queue, schedule or publish offer is
  refused (``already_publishing``) while the shadow or the saved draft has a
  pending / publishing ``PublishTask`` on one of its accounts — nothing saved;
* ``board_view.read_board``: such a card reads ``publishing`` (no Queue);
* ``schedule_post``: a reminder row is refused too while a direct publish of the
  same (post, account) is in flight (an auto row always was).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from tests.factories import (
    make_credit_purchase, make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

REV = "2026-11-15T08:00:00+00:00"


@pytest.fixture()
def chat(db, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tasks.publisher.publish_post_task.delay", lambda **kw: None)
    user = make_user(db)
    make_credit_purchase(db, user, credits=100)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.commit()
    return user, connection


def _waiting(db, user, post, connection, status="publishing"):
    """Part 1 is out, part 2 waits on its delay (``tasks/publisher/chain.py``)."""
    return make_publish_task(
        db, user, post=post, connection=connection, status=status, published_part_count=1,
        next_part_at=datetime.now(timezone.utc) + timedelta(minutes=30) if status == "publishing" else None,
    )


def _state(user, connection, post: dict) -> dict:
    return {"_turn_message": "x", "_timezone": "UTC", "_user_id": str(user.id),
            "social_connection_id": str(connection.id), "posts": [post]}


def _card(connection, **extra) -> dict:
    return {"id": "p1", "post": "Part one", "parts": ["Part one", "Part two"], "is_thread": True,
            "social_connection_id": str(connection.id), "updated_at": REV, **extra}


def _plan(action: str) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": [{"action": action, "list": "board", "post_id": "p1"}]})


@pytest.mark.parametrize("action", ["schedule_next_slot", "publish_now"])
@pytest.mark.parametrize("sent_as", ["shadow", "saved_draft"])
def test_a_card_still_publishing_is_refused_and_saves_nothing(db, chat, action, sent_as):
    user, connection = chat
    status = "session_shadow" if sent_as == "shadow" else "draft"
    post = make_post(db, user, social_connection_id=connection.id, status=status, content="Part one")
    _waiting(db, user, post, connection)
    db.commit()
    key = "db_post_id" if sent_as == "shadow" else "saved_draft_id"
    card = _card(connection, **{key: str(post.id)}, saved_revision=REV)
    before = db.query(Post).count()

    results, saved = run_plan(str(user.id), _state(user, connection, card), _plan(action))

    assert [r["code"] for r in results] == ["already_publishing"], results
    assert results[0]["connection_ids"] == [str(connection.id)]
    assert saved == {}
    db.expire_all()
    assert db.query(Post).count() == before
    assert db.query(ScheduledPost).count() == 0


def test_a_card_whose_publish_failed_with_nothing_out_queues_again(db, chat):
    """A Publish now that failed before any part went out holds nothing: the Queue saves and queues."""
    user, connection = chat
    shadow = make_post(db, user, social_connection_id=connection.id, status="session_shadow", content="Part one")
    make_publish_task(db, user, post=shadow, connection=connection, status="failed", published_part_count=0)
    db.commit()

    results, saved = run_plan(str(user.id), _state(user, connection, _card(connection, db_post_id=str(shadow.id))),
                              _plan("schedule_next_slot"))

    assert [r["code"] for r in results] == ["queued"], results
    assert "p1" in saved


# A thread whose Publish now finished (2/2) came back after a reload with
# Queue, whose click queued a second copy; one that failed after part 1 did too.
@pytest.mark.parametrize(("action", "sent_as", "outcome", "code"), [  # every two of them together once
    ("schedule_next_slot", "shadow", "success", "already_published"),
    ("publish_now", "saved_draft", "success", "already_published"),
    ("schedule_next_slot", "saved_draft", "failed", "partial_delivery"),
    ("publish_now", "shadow", "failed", "partial_delivery"),
])
def test_a_card_whose_thread_went_out_is_refused_and_saves_nothing(db, chat, action, sent_as, outcome, code):
    user, connection = chat
    status = "session_shadow" if sent_as == "shadow" else "draft"
    post = make_post(db, user, social_connection_id=connection.id, status=status, content="Part one")
    make_publish_task(db, user, post=post, connection=connection, status=outcome,
                      published_part_count=2 if outcome == "success" else 1)
    db.commit()
    key = "db_post_id" if sent_as == "shadow" else "saved_draft_id"
    card = _card(connection, **{key: str(post.id)}, saved_revision=REV)
    before = db.query(Post).count()

    results, saved = run_plan(str(user.id), _state(user, connection, card), _plan(action))

    assert [r["code"] for r in results] == [code], results
    assert results[0]["connection_ids"] == [str(connection.id)]
    assert saved == {}
    db.expire_all()
    assert db.query(Post).count() == before
    assert db.query(ScheduledPost).count() == 0


def test_another_account_of_a_published_card_still_queues(db, chat):
    """The refusal is per account: the post went out on @alt, never on @me."""
    user, connection = chat
    other = make_x_connection(db, user, platform_user_id="2", platform_username="alt")
    other.created_at = connection.created_at + timedelta(seconds=1)  # past the plan's slot: @me stays active
    shadow = make_post(db, user, social_connection_id=connection.id, status="session_shadow", content="Part one")
    make_publish_task(db, user, post=shadow, connection=other, status="success", published_part_count=2)
    db.commit()
    state = {**_state(user, connection, _card(connection, db_post_id=str(shadow.id))),
             "social_connection_ids": [str(connection.id), str(other.id)],
             "_turn_button_connection_ids": [str(connection.id)]}  # the @me version tab's click
    plan = SchedulePlan.model_validate({"operations": [
        {"action": "schedule_next_slot", "list": "board", "post_id": "p1", "connection_ids": [str(connection.id)]},
    ]})

    results, saved = run_plan(str(user.id), state, plan)

    assert [r["code"] for r in results] == ["queued"], results


def test_delivered_accounts_reads_both_tables(db, chat):
    from app.services.publish.claims import delivered_accounts

    user, connection = chat
    other = make_x_connection(db, user, platform_user_id="2", platform_username="alt")
    third = make_x_connection(db, user, platform_user_id="3", platform_username="third")
    post = make_post(db, user, social_connection_id=connection.id, status="draft")
    make_publish_task(db, user, post=post, connection=connection, status="failed", published_part_count=1)
    make_publish_task(db, user, post=post, connection=other, status="failed", published_part_count=0)
    make_scheduled_post(db, user, post=post, connection=third, status="published")
    db.commit()

    out = delivered_accounts(db, [post.id], [connection.id, other.id, third.id])

    assert out == {str(connection.id): "partial", str(third.id): "published"}


def test_publishing_accounts_reads_only_the_accounts_asked(db, chat):
    from app.services.publish.claims import publishing_accounts

    user, connection = chat
    other = make_x_connection(db, user, platform_user_id="2", platform_username="alt")
    shadow = make_post(db, user, social_connection_id=connection.id, status="session_shadow")
    _waiting(db, user, shadow, connection)
    db.commit()

    assert publishing_accounts(db, [str(shadow.id), None, "not-a-uuid"], [connection.id, other.id]) == [
        str(connection.id)
    ]
    assert publishing_accounts(db, [shadow.id], [other.id]) == []
    assert publishing_accounts(db, [], [connection.id]) == []


def test_the_get_reads_a_card_publishing_while_its_shadow_is_out(db, chat):
    from app.services.sessions.board_view import read_board

    user, connection = chat
    shadow = make_post(db, user, social_connection_id=connection.id, status="session_shadow")
    task = _waiting(db, user, shadow, connection)
    draft = make_post(db, user, social_connection_id=connection.id, status="draft")
    db.commit()
    posts = [{"id": "s", "db_post_id": str(shadow.id)},
             {"id": "d", "db_post_id": str(shadow.id), "saved_draft_id": str(draft.id)},
             {"id": "idle", "db_post_id": str(draft.id)}]

    placements = read_board({"_user_id": str(user.id), "posts": posts})["placements"]

    # And when its next part goes: the card says it (``publish/waiting.next_part``).
    waiting = placements["s"].pop("waiting")[str(connection.id)]
    assert (waiting["published"], waiting["parts"]) == (1, 2)
    assert placements["s"] == {"state": "publishing", "at": None, "connection_ids": [str(connection.id)],
                               "post_id": str(shadow.id), "sent": {str(connection.id): "publishing"},
                               # The rest of it can be stopped from the card.
                               "stoppable": {str(connection.id): str(shadow.id)}}
    # A saved card keeps its draft's id; only its state reads publishing.
    assert placements["d"]["state"] == "publishing" and placements["d"]["post_id"] == str(draft.id)
    assert "idle" not in placements

    # Once the thread went out (2/2) a reload showed Queue again.
    task.status, task.next_part_at, task.published_part_count = "success", None, 2
    db.commit()
    placements = read_board({"_user_id": str(user.id), "posts": posts})["placements"]
    assert placements["s"]["state"] == "published" and placements["s"]["connection_ids"] == [str(connection.id)]
    assert placements["d"]["state"] == "published" and placements["d"]["post_id"] == str(draft.id)

    # Failed after part 1: failed and partial (no Queue, only the Retry), on the shadow it resumes.
    task.status, task.published_part_count = "failed", 1
    db.commit()
    placements = read_board({"_user_id": str(user.id), "posts": posts})["placements"]
    for key in ("s", "d"):
        assert placements[key] == {"state": "failed", "at": None, "connection_ids": [str(connection.id)],
                                   "post_id": str(shadow.id), "partial": True,
                                   "sent": {str(connection.id): "partial"}}

    # Failed with nothing out: a shadow-only card reads failed (Queue stays), a saved card its draft.
    task.published_part_count = 0
    db.commit()
    placements = read_board({"_user_id": str(user.id), "posts": posts})["placements"]
    assert placements["s"]["state"] == "failed" and placements["s"]["partial"] is False
    assert placements["d"]["state"] == "draft_saved"


def test_a_saved_draft_whose_thread_failed_after_part_one_reads_partial(db, chat):
    from app.services.sessions.board_view import read_board

    user, connection = chat
    draft = make_post(db, user, social_connection_id=connection.id, status="draft")
    make_publish_task(db, user, post=draft, connection=connection, status="failed", published_part_count=1)
    db.commit()

    placements = read_board({"_user_id": str(user.id), "posts": [{"id": "d", "saved_draft_id": str(draft.id)}]})

    assert placements["placements"]["d"]["state"] == "failed"
    assert placements["placements"]["d"]["partial"] is True


@pytest.mark.parametrize("mode", ["auto", "reminder"])
def test_schedule_post_refuses_any_mode_while_a_thread_is_waiting(db, chat, mode):
    from app.services.publish import schedule_entry, schedule_post
    from app.services.publish.claims import DeliveryClaimConflict

    user, connection = chat
    post = make_post(db, user, social_connection_id=connection.id, status="draft")
    task = _waiting(db, user, post, connection)
    db.commit()

    with pytest.raises(DeliveryClaimConflict) as raised:
        schedule_post(db, user, post, [schedule_entry(connection.id, datetime.now(timezone.utc) + timedelta(hours=2))],
                      mode=mode, created_via="web")

    assert raised.value.status_code == 409 and raised.value.code == "delivery_claimed"
    assert raised.value.claim.id == task.id
    db.expire_all()
    assert db.query(ScheduledPost).count() == 0
