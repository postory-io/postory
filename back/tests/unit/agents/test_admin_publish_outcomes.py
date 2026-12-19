"""An admin's read-only chat shows the owner's Publish now outcomes.

The session's GET, for a non-owner (admin) read only, returns where each delivery its
``publish_status`` cards name stands — read under the session owner, limited to those ids —
so the line never polls the owner-only status reads under the admin's id.
"""
from datetime import datetime, timezone

import pytest

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import ActionCard, ChatMessage
from app.services.sessions.publish_outcomes import card_delivery_ids, read_publish_outcomes
from tests.factories import (
    make_bluesky_connection, make_post, make_publish_task, make_scheduled_post, make_user, make_x_connection,
)
from tests.factories.adk_sessions import adk_text_event, fake_adk  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

TS = 1_700_000_000.0


def _deliveries(db, owner):
    """The owner's failed X Publish now, published Bluesky Publish now and published queued row."""
    x = make_x_connection(db, owner)
    sky = make_bluesky_connection(db, owner)
    post = make_post(db, owner, social_connection_id=x.id)
    failed = make_publish_task(db, owner, post=post, connection=x, status="failed", platform="x",
                               celery_task_id="t-failed", failure_code="duplicate_content")
    done = make_publish_task(db, owner, post=post, connection=sky, status="success", platform="bluesky",
                             celery_task_id="t-done", platform_post_url="https://bsky.app/p/1")
    row = make_scheduled_post(db, owner, post, x, status="published", platform_post_url="https://x.com/p/2",
                              published_at=datetime.now(timezone.utc))
    db.commit()
    card = ActionCard(kind="publish_status", action="publish_now", post_id=str(post.id),
                      connection_ids=[str(x.id), str(sky.id)], task_ids=["t-failed", "t-done"])
    queued = ActionCard(kind="publish_status", action="publish_now", post_id=str(post.id),
                        connection_ids=[str(x.id)], scheduled_post_ids=[str(row.id)])
    return {"x": x, "sky": sky, "post": post, "failed": failed, "done": done, "row": row,
            "cards": [card, queued]}


def _message(cards):
    return ChatMessage(type="agent", timestamp=datetime.now(timezone.utc), content="", cards=cards)


def test_outcomes_are_the_owners_for_the_named_ids_only(db, fake_redis):  # noqa: F811
    owner = make_user(db)
    d = _deliveries(db, owner)
    # The owner's other publish no card of this chat names, and another user's task under a named id.
    make_publish_task(db, owner, post=d["post"], connection=d["x"], status="failed", celery_task_id="t-other")
    stranger = make_user(db)
    make_publish_task(db, stranger, status="success", celery_task_id="t-foreign")
    db.commit()
    cards = [*d["cards"], ActionCard(kind="publish_status", post_id=str(d["post"].id), connection_ids=[],
                                     task_ids=["t-foreign"])]
    out = {t.task_id: t for t in read_publish_outcomes(str(owner.id), [_message(cards)])}

    assert set(out) == {"t-failed", "t-done", str(d["row"].id)}
    assert out["t-failed"].status == "failed" and out["t-failed"].failure_code == "duplicate_content"
    assert str(out["t-failed"].connection_id) == str(d["x"].id) and out["t-failed"].platform == "x"
    assert out["t-done"].status == "completed" and out["t-done"].permalink == "https://bsky.app/p/1"
    row = out[str(d["row"].id)]
    assert (row.status, row.permalink, row.platform) == ("completed", "https://x.com/p/2", "x")
    # Read as another user: none of the owner's deliveries.
    assert read_publish_outcomes(str(stranger.id), [_message(d["cards"])]) == []


def test_card_ids_are_only_publish_status_cards():
    cards = [ActionCard(kind="receipt", action="scheduled", scheduled_post_ids=["00000000-0000-0000-0000-000000000001"]),
             ActionCard(kind="publish_status", task_ids=["a", "a"], scheduled_post_ids=["not-a-uuid"])]
    assert card_delivery_ids([_message(cards)]) == (["a"], [])


def _seed(fake_adk, owner, cards):  # noqa: F811
    return fake_adk.seed(owner.id, state={
        "_user_id": str(owner.id), "posts": [],
        ACTION_CARDS_LOG_KEY: [{"ts": TS, "cards": [c.model_dump(mode="json") for c in cards]}],
    }, events=[adk_text_event("user", "publish it", timestamp=TS - 5),
               adk_text_event("consultant", "Publishing.", timestamp=TS + 1)])


