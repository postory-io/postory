"""``credits_outlook`` on a schedule answer.

A schedule is no paid start: each call is checked against the balance
on its own and the post is charged when it goes out, so a queue built call by
call can outrun the balance while every answer says "Queued" (27
credits queued on 14). An answer that queued something now says how far the
balance reaches, by the publisher's own walk — and nothing else changes: no
refusal, no field and no extra words while the balance covers the queue.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.mcp import credit_outlook, schedule_ops
from app.models.scheduled_post import ScheduledPost
from app.services.publish_credits import publish_cost
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import _soon, solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


def _at(hours: float) -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def _member(db, monkeypatch, credits: float):
    user = make_user(db)
    if credits:
        make_credit_purchase(db, user, credits=credits)
    connection = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    as_caller(monkeypatch, db, user)
    return user, connection


def _mcp_row(db, user, connection, hours: float, price: float):
    """A queued delivery an AI app approved at ``price`` (not the plan's)."""
    return make_scheduled_post(
        db, user, make_post(db, user), connection, scheduled_at=_at(hours),
        created_via="mcp",
        confirmed_settings={"pricing_version": 0, "community_id": None, "share_with_followers": True, "credits_per_delivery": price},
    )


def test_a_free_post_is_never_announced_as_charged():
    """On a plan a post costs nothing, and the AI app repeated every credit word an answer held."""
    from app.mcp.publish_preview import chat_approval_text, public_cost

    free = {"credits_per_delivery": 0, "max_credits_per_delivery": 3, "x_posts": {"used": 1, "limit": 300}}
    assert "credit" not in schedule_ops.queued_note() + chat_approval_text(free)
    assert "max_credits_per_delivery" not in public_cost(free)
    assert public_cost({**free, "x_posts_note": "n"})["max_credits_per_delivery"] == 3
    assert "cost.credits_per_delivery" in chat_approval_text({"credits_per_delivery": 3})
