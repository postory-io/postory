"""``publish_draft`` answers with the delivery's real outcome (``publish_outcome``).

Answered ``pending`` with "call get_publish_status", a model does not poll — the
worker can fail the row on a dead token a moment later while the model tells the
user the post is on its way. So the tool waits for the row, and each outcome says in its own words what the model
may tell the user:

* ``success`` carries the permalink and the price that was charged;
* ``failed`` says NOT published, carries no price (nothing is charged on a
  failure) and, when the account is the cause, the reconnect link — even with
  the connection still reading ``valid``, which is what the publisher leaves;
* still in flight at the deadline says NOT confirmed and names
  ``get_publish_status``.

The Celery dispatch is patched (``dispatched``); the worker is the ``worker``
fixture below, which commits the row's terminal state the way
``tasks/publisher/settlement.record_publish_task_outcome`` does, on the first
poll after the dispatch.
"""

from __future__ import annotations

import uuid

import pytest

from app.config import settings
from app.models.publish_task import PublishTask
from app.services import publish_credits
from tests.factories import make_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import (  # noqa: F401  (fixture imports)
    _token,
    dispatched,
    solo,
)

#: The error the publisher stores on an X 401/403 (``tasks/publisher/failures``).
AUTH_ERROR = "Authentication failed — reconnect your X account"


@pytest.fixture()
def worker(db, monkeypatch) -> dict:
    """Fill the returned dict with column values and the first poll after the
    dispatch commits them to the row — the worker settling it — before reading.

    Left empty, nothing ever settles the row.
    """
    from app.mcp import publish_outcome

    outcome: dict = {}
    real_poll = publish_outcome._row_status

    def poll(caller, task_id):
        if outcome:
            db.query(PublishTask).filter(PublishTask.id == task_id).update(
                dict(outcome), synchronize_session=False
            )
            db.commit()
            outcome.clear()
        return real_poll(caller, task_id)

    monkeypatch.setattr(publish_outcome, "_row_status", poll)
    monkeypatch.setattr(publish_outcome, "MAX_WAIT_S", 2.0)
    monkeypatch.setattr(publish_outcome, "POLL_INTERVAL_S", 0.01)
    return outcome


@pytest.mark.db
async def test_an_auth_failure_answers_not_published_with_the_reconnect_link(
    db, fake_redis, solo, dispatched, worker
):
    """The 2026-09-19 incident, inline. The connection still reads ``valid`` —
    the publisher fails the row without touching ``token_status`` — so the
    reconnect link has to come from the row's ``failure_code`` (``auth``, what
    ``tasks/publisher/failures`` writes on an X 401/403, proven in
    ``test_publish_failure_codes``), never its error text."""
    from app.mcp.tools_publish import _approval_summary, publish_draft

    user, connection, _grant = solo
    assert connection.token_status == "valid"
    post = make_post(db, user, content="a reply")
    token = await _token(post)
    worker.update(status="failed", last_error=AUTH_ERROR, failure_code="auth")

    body = await publish_draft(post_id=str(post.id), confirmation_token=token)

    url = f"{settings.frontend_url.rstrip('/')}/accounts"
    assert body["status"] == "failed"
    assert body["note"].startswith("NOT published")
    assert "reconnect_url" in body["note"]
    assert body["last_error"] == (
        "The account needs to be reconnected in Postory before retrying."
    )
    assert body["needs_reconnect"] is True
    assert body["reconnect_url"] == url
    assert body["hint"] == (
        f"Go to {url} and click Reconnect on that account to update its token. "
        "Until then drafts and the stored archive stay readable; publishing waits."
    )
    # Nothing is charged on a failed delivery, so nothing is claimed.
    assert "credits" not in body and "credits" not in _approval_summary(body)
    assert "permalink" not in body
    assert "Authentication failed" not in str(body)


@pytest.mark.db
async def test_a_delivery_still_in_flight_answers_not_confirmed(
    db, fake_redis, solo, dispatched, worker, monkeypatch
):
    from app.mcp import publish_outcome
    from app.mcp.tools_publish import _approval_summary, publish_draft

    monkeypatch.setattr(publish_outcome, "MAX_WAIT_S", 0.05)
    user, _connection, _grant = solo
    post = make_post(db, user, content="slow")

    body = await publish_draft(
        post_id=str(post.id), confirmation_token=await _token(post)
    )

    assert body["status"] == "pending"
    assert body["note"] == publish_outcome.PENDING_NOTE
    assert "NOT confirmed" in body["note"] and "get_publish_status" in body["note"]
    for key in ("permalink", "credits", "last_error", "needs_reconnect"):
        assert key not in body, key
    assert "credits" not in _approval_summary(body)
    db.expire_all()
    assert db.query(PublishTask).one().status == "pending"


def test_an_unconfirmed_outcome_is_never_told_as_not_published():
    """Telegram, Discord, TikTok: the post may be live, so a model that hears
    "NOT published" would publish it twice."""
    from app.mcp.publish_outcome import outcome_body

    dispatch = {"task_id": str(uuid.uuid4()), "status": "pending", "post_id": str(uuid.uuid4())}
    body = outcome_body(dispatch, {
        "status": "failed", "platform": "telegram", "failure_code": "outcome_unconfirmed",
        "media_reason": None, "last_error": "x", "needs_reconnect": False,
    })

    assert body["status"] == "failed" and "NOT published" not in body["note"]
    assert "may already be live" in body["note"] and "Do not publish it again unless" in body["note"]


def test_a_partial_thread_hands_over_the_recovery_url():
    """A partial thread is ``failed`` with live parts — there is no ``partial``
    status. It must not read as "retry": a new delivery repeats the live parts."""
    from app.mcp.publish_outcome import outcome_body

    post_id = uuid.uuid4()
    dispatch = {
        "task_id": str(uuid.uuid4()),
        "status": "pending",
        "post_id": str(post_id),
        "connection_id": str(uuid.uuid4()),
        "credits": 1.5,
    }
    status = {
        "status": "failed",
        "last_error": "The delivery failed.",
        "needs_reconnect": False,
        "published_part_count": 2,
        "part_count": 3,
        "platform_post_ids": ["1", "2"],
        "permalink": None,
    }

    body = outcome_body(dispatch, status)

    assert body["status"] == "failed"
    assert (body["published_part_count"], body["part_count"]) == (2, 3)
    assert body["platform_post_ids"] == ["1", "2"]
    assert body["recovery_url"].endswith(str(post_id))
    assert "2 of 3 parts went out" in body["note"]
    assert "Do not publish again" in body["note"]
    assert "credits" not in body and "reconnect_url" not in body
    # An unreadable row confirms nothing.
    assert outcome_body(dispatch, None)["status"] == "pending"
    assert "credits" not in outcome_body(dispatch, None)


def test_the_wait_ends_before_the_tool_timeout():
    """``registry`` cancels a PUBLISH call at its timeout; a wait that ran into
    it would lose the answer to a ``TimeoutError`` after the post went out."""
    from app.mcp import publish_outcome
    from app.mcp.registry import DEFAULT_TIMEOUTS, ToolClass

    assert publish_outcome.DEADLINE_S <= DEFAULT_TIMEOUTS[ToolClass.PUBLISH] - 3
    assert publish_outcome.MAX_WAIT_S <= publish_outcome.DEADLINE_S
